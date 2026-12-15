"""
TextRenderer - 文字渲染模块
将文字渲染为透明 PNG 图片，支持多语言智能换行、描边、Emoji 等功能

Author: nanobot
Date: 2026-03-02
"""

from dataclasses import dataclass, field
from typing import Tuple, Optional, List, Union, cast
from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
from urllib.request import urlopen, Request
from urllib.error import HTTPError
import os, re, tempfile, unicodedata, math

from core.image_common import save_png_atomic as _save_png_atomic


# ============================================================================
# Emoji 源配置 - 支持国内 CDN + 兜底机制
# ============================================================================

import logging
_logger = logging.getLogger(__name__)

# Emoji 缓存：避免重复下载
_emoji_cache: dict = {}

# 失败的 emoji 记录：避免反复尝试
_failed_emojis: set = set()


def _get_bootcdn_source():
    """
    获取 BootCDN 源类（国内加速，延迟导入 pilmoji）
    
    BootCDN twemoji 格式：
    https://cdn.bootcdn.net/ajax/libs/twemoji/16.0.1/72x72/{codepoint}.png
    """
    from pilmoji.source import BaseSource
    
    class _BootCDNSource(BaseSource):
        """
        使用 BootCDN 的 twemoji 源（用于 Pilmoji）
        
        从 https://cdn.bootcdn.net/ajax/libs/twemoji/16.0.1/72x72/ 下载 emoji 图片
        
        特性：
        - 国内 CDN 加速
        - 本地缓存避免重复下载
        - 网络失败时返回 None（留空处理）
        """
        
        BASE_URL = 'https://cdn.bootcdn.net/ajax/libs/twemoji/16.0.1/72x72/'
        
        def get_emoji(self, emoji: str) -> Optional[BytesIO]:
            """获取 emoji 图片，失败时返回 None（留空）"""
            global _emoji_cache, _failed_emojis
            
            # 检查是否已经失败过
            if emoji in _failed_emojis:
                return None
            
            # 检查缓存（返回新的 BytesIO 副本）
            if emoji in _emoji_cache:
                return BytesIO(_emoji_cache[emoji])
            
            # 将 emoji 转换为 Twemoji 码点候选（无 ZWJ 时 Twemoji 惯例省略 fe0f，如 ❤️ -> 2764.png）
            raw_cp = '-'.join(f'{ord(c):x}' for c in emoji)
            no_fe0f_cp = '-'.join(f'{ord(c):x}' for c in emoji if ord(c) != 0xFE0F)
            if '\u200d' in emoji:
                candidates = [raw_cp, no_fe0f_cp]
            else:
                candidates = [no_fe0f_cp, raw_cp]
            candidates = list(dict.fromkeys(cp for cp in candidates if cp))

            last_err = None
            for codepoint in candidates:
                url = f'{self.BASE_URL}{codepoint}.png'
                try:
                    req = Request(
                        url,
                        headers={
                            'User-Agent': 'Mozilla/5.0',
                            'Accept': 'image/png,*/*'
                        }
                    )
                    with urlopen(req, timeout=10) as response:
                        data = response.read()
                        # 缓存原始字节数据（不是 BytesIO）
                        _emoji_cache[emoji] = data
                        return BytesIO(data)
                except Exception as e:
                    last_err = e

            # 记录失败，避免反复尝试
            _failed_emojis.add(emoji)
            _logger.warning(f"Failed to fetch emoji '{emoji}' from BootCDN: {last_err}")
            return None
        
        def get_discord_emoji(self, id: int) -> None:
            """Discord emoji 不支持"""
            return None
    
    return _BootCDNSource


def _clear_emoji_cache():
    """清除 emoji 缓存（用于测试或内存释放）"""
    global _emoji_cache, _failed_emojis
    _emoji_cache.clear()
    _failed_emojis.clear()


def get_failed_emojis() -> set:
    """当前进程内下载失败的 emoji，供上层在界面上如实提示（不触发重试）。"""
    return set(_failed_emojis)


# ============================================================================
# TextTokenizer - 智能分词器
# ============================================================================

class TextTokenizer:
    """
    智能分词器 - 支持中英日多语言分词
    """
    
    CJK_RANGES = [
        (0x4E00, 0x9FFF),    # CJK 统一汉字
        (0x3400, 0x4DBF),    # CJK 扩展 A
        (0x20000, 0x2A6DF),  # CJK 扩展 B
        (0x2A700, 0x2B73F),  # CJK 扩展 C
        (0x2B740, 0x2B81F),  # CJK 扩展 D
        (0x2B820, 0x2CEAF),  # CJK 扩展 E
        (0x2CF00, 0x2EE5D),  # CJK 扩展 F
        (0xF900, 0xFAFF),    # CJK 兼容汉字
    ]
    
    HIRAGANA_RANGE = (0x3040, 0x309F)
    KATAKANA_RANGE = (0x30A0, 0x30FF)
    
    CHINESE_PUNCTUATION = "，。！？；：、""''（）【】《》…—"
    JAPANESE_PUNCTUATION = "、。！？「」『』（）【】…・"
    ENGLISH_PUNCTUATION = ",.!?;:'\"()[]{}<>-"
    
    _jieba_initialized = False
    
    def __init__(self, custom_dict_path: Optional[str] = None):
        self._init_jieba(custom_dict_path)
    
    def _init_jieba(self, custom_dict_path: Optional[str] = None) -> None:
        if TextTokenizer._jieba_initialized:
            return
        
        try:
            import jieba
            
            if custom_dict_path and os.path.exists(custom_dict_path):
                jieba.load_userdict(custom_dict_path)
            
            gaming_words = [
                ("舞萌DX", 5, "n"),
                ("中二节奏", 5, "n"),
                ("谱面确认", 5, "n"),
                ("分表", 5, "n"),
                ("B50", 5, "n"),
                ("B30", 5, "n"),
                ("DX Rating", 5, "n"),
                ("AP", 5, "n"),
                ("FC", 5, "n"),
                ("全连", 5, "v"),
                ("收歌", 5, "v"),
                ("推分", 5, "v"),
                ("SSS", 5, "n"),
                ("SSSplus", 5, "n"),
            ]
            
            for word, freq, tag in gaming_words:
                jieba.add_word(word, freq, tag)
            
            TextTokenizer._jieba_initialized = True
            
        except ImportError:
            pass
    
    def tokenize(self, text: str) -> List[str]:
        if not text:
            return []
        
        has_cjk = any(self._is_chinese(c) or self._is_japanese(c) for c in text)
        
        if has_cjk:
            return self._tokenize_with_jieba(text)
        else:
            return self._tokenize_ascii(text)
    
    def _tokenize_with_jieba(self, text: str) -> List[str]:
        try:
            import jieba
            raw_tokens = list(jieba.cut(text))
            
            tokens = []
            for token in raw_tokens:
                if not token:
                    continue
                
                if '\n' in token:
                    parts = token.split('\n')
                    for i, part in enumerate(parts):
                        if part:
                            tokens.append(part)
                        if i < len(parts) - 1:
                            tokens.append('\n')
                elif len(token) == 1 and self._is_punctuation(token):
                    tokens.append(token)
                elif token == ' ' or token == '\t':
                    tokens.append(token)
                else:
                    tokens.append(token)
            
            return tokens
            
        except ImportError:
            return self._tokenize_by_char(text)
    
    def _tokenize_ascii(self, text: str) -> List[str]:
        tokens = []
        i = 0
        
        while i < len(text):
            char = text[i]
            
            if char == '\n':
                tokens.append('\n')
                i += 1
            elif char in ' \t':
                tokens.append(char)
                i += 1
            elif self._is_punctuation(char):
                tokens.append(char)
                i += 1
            else:
                word, length = self._extract_ascii_word(text, i)
                tokens.append(word)
                i += length
        
        return tokens
    
    def _tokenize_by_char(self, text: str) -> List[str]:
        tokens = []
        for char in text:
            if char == '\n':
                tokens.append('\n')
            elif char in ' \t':
                tokens.append(char)
            else:
                tokens.append(char)
        return tokens
    
    def _is_chinese(self, char: str) -> bool:
        if len(char) != 1:
            return False
        code = ord(char)
        for start, end in self.CJK_RANGES:
            if start <= code <= end:
                return True
        return False
    
    def _is_japanese(self, char: str) -> bool:
        if len(char) != 1:
            return False
        code = ord(char)
        return (self.HIRAGANA_RANGE[0] <= code <= self.HIRAGANA_RANGE[1] or
                self.KATAKANA_RANGE[0] <= code <= self.KATAKANA_RANGE[1])
    
    def _is_punctuation(self, char: str) -> bool:
        return (char in self.CHINESE_PUNCTUATION or 
                char in self.JAPANESE_PUNCTUATION or 
                char in self.ENGLISH_PUNCTUATION)
    
    def _extract_ascii_word(self, text: str, start: int) -> Tuple[str, int]:
        end = start
        while end < len(text) and text[end].isascii() and not text[end].isspace() and not self._is_punctuation(text[end]):
            end += 1
        if end == start:
            end = min(len(text), start + 1)
        return text[start:end], end - start


@dataclass
class TextStyle:
    """文字样式配置"""
    font_path: str
    font_size: int = 24
    color: str = "#FFFFFF"
    stroke_color: Optional[str] = None
    stroke_width: int = 2
    enable_markdown: bool = True

    def __post_init__(self):
        if self.font_size <= 0:
            raise ValueError(f"font_size must be positive, got {self.font_size}")
        if self.stroke_width < 0:
            raise ValueError(f"stroke_width must be non-negative, got {self.stroke_width}")


@dataclass
class LayoutConfig:
    """布局配置"""
    width: int = 800
    # 收 Optional：页 5 的『高度』是 UI 的数值输入框，用户把框清空就是 None，它会跟着
    # 样式配置一路写进来。写成 int 时静态检查在构造点就报"int|None 不给 int"，
    # 而运行时真正炸的地方是下面的 Image.new —— 所以判空放在用它的地方。
    height: Optional[int] = 600
    auto_height: bool = True
    padding: Tuple[int, int, int, int] = (20, 20, 20, 20)
    line_spacing: int = 8
    horizontal_align: str = "left"
    vertical_align: str = "top"
    max_lines: Optional[int] = None

    def __post_init__(self):
        valid_h_align = ("left", "center", "right")
        valid_v_align = ("top", "center", "bottom")
        
        if self.horizontal_align not in valid_h_align:
            raise ValueError(f"horizontal_align must be one of {valid_h_align}")
        if self.vertical_align not in valid_v_align:
            raise ValueError(f"vertical_align must be one of {valid_v_align}")
        if self.width <= 0:
            raise ValueError(f"width must be positive")


_MD_INLINE_TRIGGER_RE = re.compile(
    r'(\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|~~[^~\n]+?~~|`[^`\n]+?`'
    r'|<u>.*?</u>'
    r'|<color:[^>]+?>.*?</color>'
    r'|<bg:[^>]+?>.*?</bg>'
    r'|<size:[^>]+?>.*?</size>'
    r'|<stroke:[^>]+?>.*?</stroke>'
    r'|<font:[^>]+?>.*?</font>)',
    re.S | re.I,
)
_MD_LINE_PREFIX_RE = re.compile(r'^(\[(?:left|center|right)\]\s*|#{1,3}\s+|[-*]\s+|>\s*)', re.M | re.I)


def list_available_fonts(fonts_dir: str) -> List[str]:
    """列出可用字体文件名（.otf / .ttf）。"""
    if not fonts_dir or not os.path.isdir(fonts_dir):
        return []
    return sorted(
        f for f in os.listdir(fonts_dir)
        if os.path.isfile(os.path.join(fonts_dir, f)) and f.lower().endswith(('.otf', '.ttf', '.ttc'))
    )


def resolve_font_path(font_name: Optional[str], default_font_path: str, fonts_dir: Optional[str] = None) -> str:
    """根据字体名或文件名解析字体路径；找不到时回退到 default_font_path。"""
    if not font_name or not str(font_name).strip():
        return default_font_path
    q = str(font_name).strip()
    if os.path.isfile(q):
        return q
    search_dir = fonts_dir or (os.path.dirname(default_font_path) if default_font_path else '')
    if not search_dir or not os.path.isdir(search_dir):
        return default_font_path
    candidates = list_available_fonts(search_dir)
    q_lower = q.lower()
    for fname in candidates:
        if fname.lower() == q_lower:
            return os.path.join(search_dir, fname)
    for fname in candidates:
        stem = os.path.splitext(fname)[0].lower()
        if stem == q_lower or q_lower in fname.lower():
            return os.path.join(search_dir, fname)
    return default_font_path


def resolve_text_style_params(base_params: dict, text_style: Optional[dict], fonts_dir: Optional[str] = None) -> dict:
    """将单片段自定义样式覆写（text_style）合并到全局渲染参数上。"""
    merged = dict(base_params)
    if not isinstance(text_style, dict) or not text_style:
        return merged

    if text_style.get('font_name'):
        merged['font_path'] = resolve_font_path(text_style.get('font_name'), merged.get('font_path', ''), fonts_dir)
    if text_style.get('font_size') is not None:
        try:
            merged['font_size'] = max(10, min(140, int(text_style['font_size'])))
        except (TypeError, ValueError):
            pass
    if text_style.get('color'):
        merged['color'] = str(text_style['color']).strip()

    if 'stroke_enable' in text_style:
        if not text_style['stroke_enable']:
            merged['stroke_color'] = None
        else:
            if text_style.get('stroke_color'):
                merged['stroke_color'] = str(text_style['stroke_color']).strip()
            elif not merged.get('stroke_color'):
                merged['stroke_color'] = '#111827'
    elif text_style.get('stroke_color'):
        merged['stroke_color'] = str(text_style['stroke_color']).strip()

    if text_style.get('stroke_width') is not None:
        try:
            merged['stroke_width'] = max(0, min(12, int(text_style['stroke_width'])))
        except (TypeError, ValueError):
            pass
    if text_style.get('line_spacing') is not None:
        try:
            merged['line_spacing'] = max(0, min(60, int(text_style['line_spacing'])))
        except (TypeError, ValueError):
            pass
    if text_style.get('horizontal_align') in ('left', 'center', 'right'):
        merged['horizontal_align'] = text_style['horizontal_align']

    return merged


@dataclass
class _MdSpan:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    code: bool = False
    color: Optional[str] = None
    bg_color: Optional[str] = None
    stroke_color: Optional[str] = None
    font_size_override: Optional[int] = None
    font_scale: Optional[float] = None
    font_name: Optional[str] = None


@dataclass
class _MdVisualLine:
    spans: List[_MdSpan]
    font_size: int
    indent: int = 0
    quote_bar: bool = False
    line_width: int = 0
    line_height: int = 0
    is_empty: bool = False
    align: Optional[str] = None


def _has_markdown_syntax(text: str) -> bool:
    if not text:
        return False
    return bool(_MD_LINE_PREFIX_RE.search(text) or _MD_INLINE_TRIGGER_RE.search(text))


def _parse_size_spec(raw_val: str) -> Tuple[Optional[int], Optional[float]]:
    val = (raw_val or '').strip().lower()
    if not val:
        return None, None
    if val.endswith('x'):
        try:
            scale = float(val[:-1])
            return None, max(0.5, min(3.0, scale))
        except ValueError:
            return None, None
    if val.endswith('px'):
        val = val[:-2].strip()
    try:
        px = int(round(float(val)))
        return max(10, min(160, px)), None
    except ValueError:
        return None, None


def _parse_inline_markdown(
    text: str,
    bold: bool = False,
    italic: bool = False,
    underline: bool = False,
    strike: bool = False,
    color: Optional[str] = None,
    bg_color: Optional[str] = None,
    stroke_color: Optional[str] = None,
    font_size_override: Optional[int] = None,
    font_scale: Optional[float] = None,
    font_name: Optional[str] = None,
) -> List[_MdSpan]:
    """解析行内富文本（粗体/斜体/下划线/删除线/高亮/颜色/底色/字号/描边/字体）。"""
    if not text:
        return []
    spans: List[_MdSpan] = []
    i = 0
    n = len(text)
    buf: List[str] = []

    def _flush():
        if buf:
            spans.append(_MdSpan(
                "".join(buf),
                bold=bold,
                italic=italic,
                underline=underline,
                strike=strike,
                color=color,
                bg_color=bg_color,
                stroke_color=stroke_color,
                font_size_override=font_size_override,
                font_scale=font_scale,
                font_name=font_name,
            ))
            buf.clear()

    def _recurse(sub: str, **overrides) -> List[_MdSpan]:
        kw = {
            "bold": bold,
            "italic": italic,
            "underline": underline,
            "strike": strike,
            "color": color,
            "bg_color": bg_color,
            "stroke_color": stroke_color,
            "font_size_override": font_size_override,
            "font_scale": font_scale,
            "font_name": font_name,
        }
        kw.update(overrides)
        return _parse_inline_markdown(sub, **kw)

    while i < n:
        ch = text[i]
        if ch == '\\' and i + 1 < n and text[i + 1] in ('*', '~', '`', '<', '\\'):
            buf.append(text[i + 1])
            i += 2
            continue

        if text.startswith('**', i):
            end = text.find('**', i + 2)
            if end != -1 and end > i + 2:
                _flush()
                spans.extend(_recurse(text[i + 2:end], bold=True))
                i = end + 2
                continue

        if text.startswith('~~', i):
            end = text.find('~~', i + 2)
            if end != -1 and end > i + 2:
                _flush()
                spans.extend(_recurse(text[i + 2:end], strike=True))
                i = end + 2
                continue

        if ch == '`':
            end = text.find('`', i + 1)
            if end != -1 and end > i + 1:
                _flush()
                spans.append(_MdSpan(
                    text[i + 1:end],
                    bold=bold,
                    italic=italic,
                    underline=underline,
                    strike=strike,
                    code=True,
                    color=color,
                    bg_color=bg_color,
                    stroke_color=stroke_color,
                    font_size_override=font_size_override,
                    font_scale=font_scale,
                    font_name=font_name,
                ))
                i = end + 1
                continue

        if ch == '*':
            end = text.find('*', i + 1)
            if end != -1 and end > i + 1:
                _flush()
                spans.extend(_recurse(text[i + 1:end], italic=True))
                i = end + 1
                continue

        lower_rest = text[i:].lower()
        if lower_rest.startswith('<u>'):
            close = text.lower().find('</u>', i + 3)
            if close != -1:
                _flush()
                spans.extend(_recurse(text[i + 3:close], underline=True))
                i = close + 4
                continue

        matched_tag = None
        for tag_name in ('color', 'bg', 'size', 'stroke', 'font'):
            prefix = f'<{tag_name}:'
            if lower_rest.startswith(prefix):
                gt = text.find('>', i + len(prefix))
                if gt != -1:
                    close_tag = f'</{tag_name}>'
                    close = text.lower().find(close_tag, gt + 1)
                    if close != -1:
                        matched_tag = (tag_name, text[i + len(prefix):gt].strip(), gt + 1, close, len(close_tag))
                break

        if matched_tag is not None:
            tag_name, tag_val, body_start, body_end, close_len = matched_tag
            _flush()
            if tag_name == 'color':
                spans.extend(_recurse(text[body_start:body_end], color=tag_val or color))
            elif tag_name == 'bg':
                spans.extend(_recurse(text[body_start:body_end], bg_color=tag_val or bg_color))
            elif tag_name == 'stroke':
                spans.extend(_recurse(text[body_start:body_end], stroke_color=tag_val or stroke_color))
            elif tag_name == 'font':
                spans.extend(_recurse(text[body_start:body_end], font_name=tag_val or font_name))
            elif tag_name == 'size':
                px, sc = _parse_size_spec(tag_val)
                if px is not None:
                    spans.extend(_recurse(text[body_start:body_end], font_size_override=px, font_scale=None))
                elif sc is not None:
                    spans.extend(_recurse(text[body_start:body_end], font_size_override=None, font_scale=sc))
                else:
                    spans.extend(_recurse(text[body_start:body_end]))
            i = body_end + close_len
            continue

        buf.append(ch)
        i += 1

    _flush()
    return spans


class TextRenderer:
    """
    文字渲染器 - 将文字渲染为透明 PNG 图片
    
    使用 Pilmoji 库支持 Emoji 渲染
    """
    
    _tokenizer: Optional[TextTokenizer] = None
    
    def __init__(self, style: TextStyle, layout: LayoutConfig):
        self.style = style
        self.layout = layout
        self._font: Optional[ImageFont.FreeTypeFont] = None
        self._font_cache: dict = {}
        self._original_font_size = style.font_size
        
        if TextRenderer._tokenizer is None:
            TextRenderer._tokenizer = TextTokenizer()
    
    @classmethod
    def tokenizer(cls) -> "TextTokenizer":
        """取分词器。__init__ 里保证过它非 None，但那是另一处赋值的隐式约定，
        静态上 _tokenizer 仍是 Optional——两处 tokenize 调用各报一条，这里把约定落成返回类型。"""
        if TextRenderer._tokenizer is None:
            TextRenderer._tokenizer = TextTokenizer()
        return TextRenderer._tokenizer

    @classmethod
    def set_custom_dict(cls, dict_path: str) -> None:
        cls._tokenizer = TextTokenizer(dict_path)
    
    @property
    def font(self) -> ImageFont.FreeTypeFont:
        if self._font is None:
            self._load_font()
        if self._font is None:
            # 声明的是 FreeTypeFont，就不能把 None 交出去——否则调用方拿着 None
            # 继续画字，崩在离原因很远的地方
            raise RuntimeError(f"字体未能加载（检查 {getattr(self, 'font_path', '?')}）")
        return self._font
    
    def _load_font(self, size: Optional[int] = None) -> None:
        font_size = size if size is not None else self.style.font_size
        
        if not os.path.exists(self.style.font_path):
            raise FileNotFoundError(f"Font file not found: {self.style.font_path}")
        
        try:
            self._font = ImageFont.truetype(self.style.font_path, font_size)
            self.style.font_size = font_size
        except Exception as e:
            raise RuntimeError(f"Failed to load font: {e}")
    
    def _set_font_size(self, size: int) -> None:
        self._load_font(size)
    
    @staticmethod
    def _has_emoji(text: str) -> bool:
        """检查文本是否包含 emoji（含新版 emoji、旗帜与 keycap 序列）"""
        try:
            import emoji
        except ImportError:
            pass
        else:
            if emoji.emoji_list(text):
                return True

        # emoji 包不可用时的兜底：按码位范围判断。旧范围停在 1F9FF，漏掉了
        # 1FA70–1FAFF（🩰 等新 emoji）、1F1E6–1F1FF（国旗）和 keycap 的
        # 组合符 20E3/VS16，这些字符会走普通文字路径渲染成方框。
        for char in text:
            code = ord(char)
            if (0x1F000 <= code <= 0x1FAFF or
                0x2600 <= code <= 0x27BF or
                0x2300 <= code <= 0x23FF or
                0x2B00 <= code <= 0x2BFF or
                0xFE00 <= code <= 0xFE0F or
                code == 0x20E3):
                return True
        return False
    
    def _wrap_text_for_pilmoji(self, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
        """
        为 Pilmoji 准备文本换行
        
        由于 Pilmoji 的 getsize 方法可以正确处理 emoji，
        我们使用它来计算行宽
        """
        try:
            from pilmoji import Pilmoji
            
            # 创建临时图片用于 Pilmoji
            temp_img = Image.new('RGBA', (1, 1), (0, 0, 0, 0))
            
            def measure(value: str) -> int:
                with Pilmoji(temp_img, source=_get_bootcdn_source()()) as pilmoji:
                    bbox = pilmoji.getsize(value, font=font)
                return bbox[0]

            lines = []
            paragraphs = text.split('\n')
            
            for para in paragraphs:
                if not para:
                    lines.append('')
                    continue
                
                # 使用分词器进行分词
                tokens = self.tokenizer().tokenize(para)
                
                current_line = ""
                
                for token in tokens:
                    test_line = current_line + token
                    
                    # 使用 Pilmoji 计算宽度
                    width = measure(test_line)
                    
                    if width <= max_width:
                        current_line = test_line
                    else:
                        if current_line:
                            lines.append(current_line)
                            current_line = ""

                        # 当前行已提交后 token 仍需单独适配：能放下就整词换行，
                        # 放不下才逐字符拆，否则超长单词会整词越过右边距
                        if measure(token) <= max_width:
                            current_line = token
                        else:
                            for char in token:
                                test_line = current_line + char
                                width = measure(test_line)
                                
                                if width <= max_width:
                                    current_line = test_line
                                else:
                                    if current_line:
                                        lines.append(current_line)
                                    current_line = char
                
                if current_line:
                    lines.append(current_line)
            
            return lines if lines else ['']
            
        except ImportError:
            # Pilmoji 未安装，回退到普通换行
            return self._wrap_text_simple(text, font, max_width)
    
    def _wrap_text_simple(self, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
        """简单换行（不考虑 emoji）"""
        lines = []
        paragraphs = text.split('\n')
        
        for para in paragraphs:
            if not para:
                lines.append('')
                continue
            
            tokens = self.tokenizer().tokenize(para)
            current_line = ""
            
            for token in tokens:
                test_line = current_line + token
                bbox = font.getbbox(test_line)
                width = bbox[2] - bbox[0]
                
                if width <= max_width:
                    current_line = test_line
                else:
                    if current_line:
                        lines.append(current_line)
                        current_line = ""

                    # 当前行已提交后 token 仍需单独适配：能放下就整词换行，
                    # 放不下才逐字符拆，否则超长单词会整词越过右边距
                    token_bbox = font.getbbox(token)
                    if token_bbox[2] - token_bbox[0] <= max_width:
                        current_line = token
                    else:
                        for char in token:
                            test_line = current_line + char
                            bbox = font.getbbox(test_line)
                            width = bbox[2] - bbox[0]
                            
                            if width <= max_width:
                                current_line = test_line
                            else:
                                if current_line:
                                    lines.append(current_line)
                                current_line = char
            
            if current_line:
                lines.append(current_line)
        
        return lines if lines else ['']
    
    # def render(self, text: str, auto_scale: bool = True) -> Image.Image:
    #     """渲染文字为 PIL Image 对象"""
    #     if not text:
    #         return Image.new("RGBA", (self.layout.width, 1), (0, 0, 0, 0))
        
    #     max_width = self.layout.width - self.layout.padding[1] - self.layout.padding[3]
        
    #     # 检查是否包含 emoji
    #     has_emoji = self._has_emoji(text)
        
    #     # 换行处理 - 带兜底机制
    #     use_pilmoji = False
    #     if has_emoji:
    #         try:
    #             from pilmoji import Pilmoji
    #             lines = self._wrap_text_for_pilmoji(text, self.font, max_width)
    #             use_pilmoji = True
    #         except Exception as e:
    #             # Pilmoji 任何错误都回退到简单模式
    #             _logger.warning(f"Pilmoji failed, fallback to simple mode: {e}")
    #             lines = self._wrap_text_simple(text, self.font, max_width)
    #             use_pilmoji = False
    #     else:
    #         lines = self._wrap_text_simple(text, self.font, max_width)
    #         use_pilmoji = False
        
    #     # 计算行高和总高度
    #     line_heights = []
    #     line_widths = []
        
    #     # 获取基础行高
    #     sample_bbox = self.font.getbbox("测试Ay")
    #     base_line_height = sample_bbox[3] - sample_bbox[1]
        
    #     if use_pilmoji:
    #         temp_img = Image.new('RGBA', (1, 1), (0, 0, 0, 0))
    #         for line in lines:
    #             if line:
    #                 with Pilmoji(temp_img, source=_get_bootcdn_source()()) as pilmoji:
    #                     w, h = pilmoji.getsize(line, font=self.font)
    #                     line_widths.append(w)
    #                     line_heights.append(max(h, base_line_height))
    #             else:
    #                 line_widths.append(0)
    #                 line_heights.append(base_line_height)
    #     else:
    #         for line in lines:
    #             if line:
    #                 bbox = self.font.getbbox(line)
    #                 line_widths.append(bbox[2] - bbox[0])
    #                 line_heights.append(bbox[3] - bbox[1])
    #             else:
    #                 line_widths.append(0)
    #                 line_heights.append(base_line_height)
        
    #     total_text_height = sum(line_heights) + self.layout.line_spacing * max(0, len(lines) - 1)
        
    #     # 计算图片高度
    #     if self.layout.auto_height:
    #         image_height = total_text_height + self.layout.padding[0] + self.layout.padding[2]
    #     else:
    #         image_height = self.layout.height
        
    #     # 创建透明图片
    #     image = Image.new("RGBA", (self.layout.width, image_height), (0, 0, 0, 0))
        
    #     # 计算起始 Y 坐标
    #     if self.layout.vertical_align == "top":
    #         current_y = self.layout.padding[0]
    #     elif self.layout.vertical_align == "center":
    #         current_y = self.layout.padding[0] + (image_height - self.layout.padding[0] - self.layout.padding[2] - total_text_height) // 2
    #     else:
    #         current_y = image_height - self.layout.padding[2] - total_text_height
        
    #     # 绘制文本
    #     if use_pilmoji:
    #         self._draw_with_pilmoji(image, lines, line_widths, line_heights, current_y)
    #     else:
    #         self._draw_simple(image, lines, line_widths, line_heights, current_y)
        
    #     return image
    
    def _get_font_by_size(self, size: int, font_path: Optional[str] = None) -> ImageFont.FreeTypeFont:
        size = max(8, int(size))
        target_path = font_path or self.style.font_path
        if size == self.style.font_size and target_path == self.style.font_path and self._font is not None:
            return self._font
        cache_key = (target_path, size)
        cached = self._font_cache.get(cache_key)
        if cached is None:
            if not os.path.exists(target_path):
                raise FileNotFoundError(f"Font file not found: {target_path}")
            cached = ImageFont.truetype(target_path, size)
            self._font_cache[cache_key] = cached
        return cached

    def _get_font_for_span(self, span: _MdSpan, base_font_size: int) -> ImageFont.FreeTypeFont:
        if span.font_size_override is not None:
            sz = span.font_size_override
        elif span.font_scale is not None:
            sz = max(10, int(round(base_font_size * span.font_scale)))
        else:
            sz = base_font_size
        fpath = resolve_font_path(
            span.font_name,
            self.style.font_path,
            os.path.dirname(self.style.font_path) if self.style.font_path else None,
        )
        return self._get_font_by_size(sz, fpath)

    def _measure_span(self, span: _MdSpan, font: ImageFont.FreeTypeFont) -> Tuple[int, int]:
        if not span.text:
            return 0, 0
        bbox = font.getbbox(span.text)
        w = max(0, int(math.ceil(bbox[2] - bbox[0])))
        ascent, descent = font.getmetrics()
        h = max(int(bbox[3] - bbox[1]), ascent + descent)
        if span.bold:
            w += max(1, round(font.size * 0.05))
        if span.italic:
            w += max(2, int(round(h * 0.22)))
        if span.code:
            w += 10
        elif span.bg_color:
            w += 8
        return w, h

    @staticmethod
    def _same_span_style(a: _MdSpan, b: _MdSpan) -> bool:
        return (
            a.bold == b.bold
            and a.italic == b.italic
            and a.underline == b.underline
            and a.strike == b.strike
            and a.code == b.code
            and a.color == b.color
            and a.bg_color == b.bg_color
            and a.stroke_color == b.stroke_color
            and a.font_size_override == b.font_size_override
            and a.font_scale == b.font_scale
            and a.font_name == b.font_name
        )

    @staticmethod
    def _clone_span_with_text(sp: _MdSpan, text: str) -> _MdSpan:
        return _MdSpan(
            text=text,
            bold=sp.bold,
            italic=sp.italic,
            underline=sp.underline,
            strike=sp.strike,
            code=sp.code,
            color=sp.color,
            bg_color=sp.bg_color,
            stroke_color=sp.stroke_color,
            font_size_override=sp.font_size_override,
            font_scale=sp.font_scale,
            font_name=sp.font_name,
        )

    def _wrap_md_paragraph(
        self,
        spans: List[_MdSpan],
        font: ImageFont.FreeTypeFont,
        max_width: int,
        first_indent: int,
        cont_indent: int,
        quote_bar: bool,
        align: Optional[str] = None,
    ) -> List[_MdVisualLine]:
        ascent, descent = font.getmetrics()
        base_h = ascent + descent
        if not spans:
            return [_MdVisualLine([], font.size, indent=first_indent, quote_bar=quote_bar,
                                 line_width=0, line_height=base_h, is_empty=True, align=align)]

        # 拆分成带样式的词元，复用 TextTokenizer 保持中英日换行习惯一致
        styled_tokens: List[_MdSpan] = []
        for sp in spans:
            if not sp.text:
                continue
            for tok in (self.tokenizer().tokenize(sp.text) or [sp.text]):
                styled_tokens.append(self._clone_span_with_text(sp, tok))

        lines: List[_MdVisualLine] = []
        cur_spans: List[_MdSpan] = []
        cur_w = 0
        cur_h = base_h
        is_first = True

        def _commit():
            nonlocal cur_spans, cur_w, cur_h, is_first
            indent = first_indent if is_first else cont_indent
            merged: List[_MdSpan] = []
            for s in cur_spans:
                if merged and self._same_span_style(merged[-1], s):
                    merged[-1] = self._clone_span_with_text(s, merged[-1].text + s.text)
                else:
                    merged.append(s)
            lines.append(_MdVisualLine(
                spans=merged, font_size=font.size, indent=indent,
                quote_bar=quote_bar, line_width=cur_w, line_height=cur_h,
                is_empty=(len(merged) == 0), align=align,
            ))
            cur_spans = []
            cur_w = 0
            cur_h = base_h
            is_first = False

        for tok in styled_tokens:
            avail = max(40, max_width - (first_indent if is_first else cont_indent))
            tok_font = self._get_font_for_span(tok, font.size)
            tw, th = self._measure_span(tok, tok_font)
            if cur_w + tw <= avail:
                cur_spans.append(tok)
                cur_w += tw
                cur_h = max(cur_h, th)
                continue

            if cur_spans:
                _commit()

            avail = max(40, max_width - (first_indent if is_first else cont_indent))
            if tw <= avail:
                cur_spans.append(tok)
                cur_w = tw
                cur_h = max(cur_h, th)
            else:
                for ch in tok.text:
                    ch_sp = self._clone_span_with_text(tok, ch)
                    cw, ch_h = self._measure_span(ch_sp, tok_font)
                    avail = max(40, max_width - (first_indent if is_first else cont_indent))
                    if cur_w + cw <= avail or not cur_spans:
                        cur_spans.append(ch_sp)
                        cur_w += cw
                        cur_h = max(cur_h, ch_h)
                    else:
                        _commit()
                        cur_spans.append(ch_sp)
                        cur_w = cw
                        cur_h = max(base_h, ch_h)

        if cur_spans:
            _commit()
        return lines

    def _render_markdown(self, text: str) -> Image.Image:
        max_width = max(40, self.layout.width - self.layout.padding[1] - self.layout.padding[3])
        base_size = self.style.font_size
        base_font = self.font
        visual_lines: List[_MdVisualLine] = []

        for raw_para in text.split('\n'):
            if not raw_para:
                ascent, descent = base_font.getmetrics()
                visual_lines.append(_MdVisualLine(
                    [], base_size, line_width=0, line_height=ascent + descent, is_empty=True
                ))
                continue

            # 行首標記可疊加：對齊 [center] / 段落類型 > 或 - / 標題 # ## ###
            # 舊寫法只認一種前綴，導致「引用＋標題」「對齊＋引用」這種組合會被當成內文。
            line_align: Optional[str] = None
            line_type = "p"
            heading_level = 0
            while True:
                m = re.match(r'^\[(left|center|right)\]\s*', raw_para, re.I)
                if m:
                    line_align = m.group(1).lower()
                    raw_para = raw_para[m.end():]
                    continue
                m = re.match(r'^(#{1,3})\s+', raw_para)
                if m:
                    heading_level = len(m.group(1))
                    raw_para = raw_para[m.end():]
                    continue
                m = re.match(r'^>\s*', raw_para)
                if m:
                    line_type = "quote"
                    raw_para = raw_para[m.end():]
                    continue
                m = re.match(r'^[-*]\s+', raw_para)
                if m:
                    line_type = "bullet"
                    raw_para = raw_para[m.end():]
                    continue
                break

            if not raw_para:
                ascent, descent = base_font.getmetrics()
                visual_lines.append(_MdVisualLine(
                    [], base_size, line_width=0, line_height=ascent + descent, is_empty=True, align=line_align
                ))
                continue

            spans = _parse_inline_markdown(raw_para, bold=bool(heading_level))
            para_font = base_font
            if heading_level:
                scale = {1: 1.35, 2: 1.22, 3: 1.12}.get(heading_level, 1.12)
                f_size = max(base_size + 2, int(round(base_size * scale)))
                para_font = self._get_font_by_size(f_size)

            indent = 0
            lead_w = 0
            quote_bar = False
            if line_type == "quote":
                indent = max(16, int(base_size * 0.7))
                quote_bar = True
            elif line_type == "bullet":
                bullet_span = _MdSpan("• ", bold=True)
                lead_w, _ = self._measure_span(bullet_span, para_font)
                spans = [bullet_span] + spans

            visual_lines.extend(self._wrap_md_paragraph(
                spans, para_font, max_width, indent, lead_w if line_type == "bullet" else indent,
                quote_bar, align=line_align,
            ))

        total_text_height = sum(vl.line_height for vl in visual_lines) + self.layout.line_spacing * max(0, len(visual_lines) - 1)
        has_emoji = self._has_emoji(text)
        if self.layout.auto_height:
            safe_margin = base_size // 2 if has_emoji else 4
            image_height = total_text_height + self.layout.padding[0] + self.layout.padding[2] + safe_margin
        else:
            image_height = self.layout.height
            if image_height is None:
                raise ValueError("关掉了「自动计算高度」却没填画面高度：勾回自动高度，或给「高度」填一个数")

        image = Image.new("RGBA", (self.layout.width, image_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        if self.layout.vertical_align == "top":
            current_y = self.layout.padding[0]
        elif self.layout.vertical_align == "center":
            current_y = self.layout.padding[0] + (image_height - self.layout.padding[0] - self.layout.padding[2] - total_text_height) // 2
        else:
            current_y = image_height - self.layout.padding[2] - total_text_height

        default_color = self._parse_color(self.style.color)
        stroke_rgba = self._parse_color(self.style.stroke_color) if (self.style.stroke_color and self.style.stroke_width > 0) else None
        pilmoji_cls = None
        if has_emoji:
            try:
                from pilmoji import Pilmoji
                pilmoji_cls = Pilmoji
            except Exception:
                pilmoji_cls = None

        for vl in visual_lines:
            if vl.is_empty:
                current_y += vl.line_height + self.layout.line_spacing
                continue
            total_w = vl.indent + vl.line_width
            eff_align = vl.align or self.layout.horizontal_align
            if eff_align == "left":
                line_x = self.layout.padding[3]
            elif eff_align == "center":
                line_x = self.layout.padding[3] + (max_width - total_w) // 2
            else:
                line_x = self.layout.width - self.layout.padding[1] - total_w

            if vl.quote_bar:
                bar_x = line_x + 4
                bar_color = (default_color[0], default_color[1], default_color[2], 190)
                draw.rounded_rectangle(
                    [bar_x, int(current_y + 2), bar_x + 4, int(current_y + vl.line_height - 2)],
                    radius=2,
                    fill=bar_color,
                )

            cursor_x = line_x + vl.indent
            for sp in vl.spans:
                sp_font = self._get_font_for_span(sp, vl.font_size)
                sp_w, sp_h = self._measure_span(sp, sp_font)
                sp_color = self._parse_color(sp.color) if sp.color else default_color
                sp_stroke = self._parse_color(sp.stroke_color) if sp.stroke_color else stroke_rgba
                span_y = current_y + max(0, int((vl.line_height - sp_h) * 0.65))

                if sp.code:
                    draw.rounded_rectangle(
                        [int(cursor_x + 1), int(span_y + 1), int(cursor_x + sp_w - 1), int(span_y + sp_h - 1)],
                        radius=5,
                        fill=(40, 48, 64, 150),
                        outline=(255, 255, 255, 90),
                        width=1,
                    )
                    if sp.color is None:
                        sp_color = (255, 232, 163, 255)
                elif sp.bg_color:
                    bg_rgba = self._parse_color(sp.bg_color)
                    draw.rounded_rectangle(
                        [int(cursor_x + 1), int(span_y + 1), int(cursor_x + sp_w - 1), int(span_y + sp_h - 1)],
                        radius=5,
                        fill=(bg_rgba[0], bg_rgba[1], bg_rgba[2], 190 if bg_rgba[3] == 255 else bg_rgba[3]),
                    )

                h_pad = 5 if sp.code else (4 if sp.bg_color else 0)
                text_x = cursor_x + h_pad
                self._draw_md_span(
                    image, draw, sp, sp_font, text_x, span_y, sp_w, sp_h,
                    sp_color, sp_stroke, pilmoji_cls
                )
                if sp.underline:
                    ul_y = int(span_y + sp_h - max(2, sp_font.size // 10))
                    draw.line([(int(text_x), ul_y), (int(cursor_x + sp_w - h_pad), ul_y)],
                              fill=sp_color, width=max(2, sp_font.size // 14))
                if sp.strike:
                    strike_y = int(span_y + sp_h * 0.54)
                    draw.line([(int(text_x), strike_y), (int(cursor_x + sp_w - h_pad), strike_y)],
                              fill=sp_color, width=max(2, sp_font.size // 12))
                cursor_x += sp_w

            current_y += vl.line_height + self.layout.line_spacing

        return image

    def _draw_md_span(
        self,
        image: Image.Image,
        draw: ImageDraw.ImageDraw,
        span: _MdSpan,
        font: ImageFont.FreeTypeFont,
        x: float,
        y: float,
        span_w: int,
        span_h: int,
        color: Tuple[int, int, int, int],
        stroke_rgba: Optional[Tuple[int, int, int, int]],
        pilmoji_cls,
    ) -> None:
        bold_dx = max(1, round(font.size * 0.04)) if span.bold else 0
        offsets = [(0, 0), (bold_dx, 0)] if bold_dx else [(0, 0)]

        if span.italic:
            pad = max(6, self.style.stroke_width + 2)
            shear = 0.22
            canvas_w = max(8, span_w + pad * 2)
            canvas_h = max(8, span_h + pad * 2)
            tmp = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            tdraw = ImageDraw.Draw(tmp)
            if stroke_rgba is not None:
                for ox, oy in offsets:
                    for angle in range(0, 360, 45):
                        dx = self.style.stroke_width * math.cos(math.radians(angle))
                        dy = self.style.stroke_width * math.sin(math.radians(angle))
                        tdraw.text((pad + ox + dx, pad + oy + dy), span.text, font=font, fill=stroke_rgba)
            for ox, oy in offsets:
                tdraw.text((pad + ox, pad + oy), span.text, font=font, fill=color)
            sheared = tmp.transform(
                (canvas_w, canvas_h),
                Image.Transform.AFFINE,
                (1.0, shear, -shear * (canvas_h * 0.65), 0.0, 1.0, 0.0),
                resample=Image.Resampling.BICUBIC,
            )
            dx0, dy0 = int(x - pad), int(y - pad)
            crop_x = max(0, -dx0)
            crop_y = max(0, -dy0)
            if crop_x or crop_y:
                sheared = sheared.crop((crop_x, crop_y, sheared.width, sheared.height))
                dx0 = max(0, dx0)
                dy0 = max(0, dy0)
            if dx0 < image.width and dy0 < image.height and sheared.width > 0 and sheared.height > 0:
                image.alpha_composite(sheared, (dx0, dy0))
            return

        if pilmoji_cls is not None and self._has_emoji(span.text):
            try:
                with pilmoji_cls(image, source=_get_bootcdn_source()()) as pilmoji:
                    if stroke_rgba is not None:
                        for ox, oy in offsets:
                            for angle in range(0, 360, 45):
                                dx = self.style.stroke_width * math.cos(math.radians(angle))
                                dy = self.style.stroke_width * math.sin(math.radians(angle))
                                pilmoji.text(cast(Tuple[int, int], (x + ox + dx, y + oy + dy)),
                                             span.text, fill=stroke_rgba, font=font)
                    for ox, oy in offsets:
                        pilmoji.text(cast(Tuple[int, int], (x + ox, y + oy)), span.text, fill=color, font=font)
                return
            except Exception as e:
                _logger.warning(f"Pilmoji span fallback: {e}")

        if stroke_rgba is not None:
            for ox, oy in offsets:
                for angle in range(0, 360, 45):
                    dx = self.style.stroke_width * math.cos(math.radians(angle))
                    dy = self.style.stroke_width * math.sin(math.radians(angle))
                    draw.text((x + ox + dx, y + oy + dy), span.text, font=font, fill=stroke_rgba)
        for ox, oy in offsets:
            draw.text((x + ox, y + oy), span.text, font=font, fill=color)

    @staticmethod
    def _sanitize_render_text(text: str) -> str:
        """清理会落到中文字体层渲染成豆腐块的不可见控制符与孤立变体选择符。

        例如 Windows 表情面板常产出 ``😭\\ufe0f``（U+1F62D + U+FE0F），pilmoji 仅把
        ``😭`` 当作 emoji 绘制，残余的 ``\\ufe0f`` 交给 FreeType 后因无字形而显示为
        ``☒``。此处仅剥离未被 ``emoji.emoji_list`` 吸收的孤立 VS15/VS16，保留
        ``❤️``（\\u2764\\ufe0f）、``1️⃣`` 等合法序列中的变体选择符。
        """
        if not text:
            return text
        cleaned = text.replace("\u200b", "").replace("\ufeff", "")
        if "\ufe0f" not in cleaned and "\ufe0e" not in cleaned:
            return cleaned
        try:
            import emoji as _emoji
            covered: set = set()
            for item in _emoji.emoji_list(cleaned):
                covered.update(range(item["match_start"], item["match_end"]))
            return "".join(
                ch for idx, ch in enumerate(cleaned)
                if ch not in ("\ufe0e", "\ufe0f") or idx in covered
            )
        except Exception:
            return cleaned.replace("\ufe0e", "").replace("\ufe0f", "")

    def render(self, text: str, auto_scale: bool = True) -> Image.Image:
        """渲染文字为 PIL Image 对象"""
        if not text:
            return Image.new("RGBA", (self.layout.width, 1), (0, 0, 0, 0))

        text = self._sanitize_render_text(text)
        if not text:
            return Image.new("RGBA", (self.layout.width, 1), (0, 0, 0, 0))

        if self.style.enable_markdown and _has_markdown_syntax(text):
            return self._render_markdown(text)
        
        max_width = self.layout.width - self.layout.padding[1] - self.layout.padding[3]
        
        # 检查是否包含 emoji
        has_emoji = self._has_emoji(text)
        
        # 换行处理 - 带兜底机制
        use_pilmoji = False
        if has_emoji:
            try:
                from pilmoji import Pilmoji
                lines = self._wrap_text_for_pilmoji(text, self.font, max_width)
                use_pilmoji = True
            except Exception as e:
                _logger.warning(f"Pilmoji failed, fallback to simple mode: {e}")
                lines = self._wrap_text_simple(text, self.font, max_width)
                use_pilmoji = False
        else:
            lines = self._wrap_text_simple(text, self.font, max_width)
            use_pilmoji = False
        
        # 计算行高和总高度
        line_heights = []
        line_widths = []
        
        # 获取基础行高
        ascent, descent = self.font.getmetrics()
        base_line_height = ascent + descent
        
        if use_pilmoji:
            from pilmoji import Pilmoji   # 就地导入：原来那个在别的方法的 try 里，
                                          # 走到这条路径时名字可能根本没绑定
            temp_img = Image.new('RGBA', (1, 1), (0, 0, 0, 0))
            for line in lines:
                if line:
                    with Pilmoji(temp_img, source=_get_bootcdn_source()()) as pilmoji:
                        w, h = pilmoji.getsize(line, font=self.font)
                        line_widths.append(w)
                        
                        # 修复：检测是否包含 emoji
                        has_emoji_in_line = self._has_emoji(line)
                        if has_emoji_in_line:
                            # Emoji 需要更多空间，使用字体大小的 1.5 倍
                            line_height = int(self.style.font_size * 1.5)
                        else:
                            # 普通文本使用实际高度和基础行高的最大值
                            line_height = max(h, base_line_height)
                        line_heights.append(line_height)
                else:
                    line_widths.append(0)
                    line_heights.append(base_line_height)
        else:
            for line in lines:
                if line:
                    bbox = self.font.getbbox(line)
                    line_widths.append(bbox[2] - bbox[0])
                    line_heights.append(bbox[3] - bbox[1])
                else:
                    line_widths.append(0)
                    line_heights.append(base_line_height)
        
        total_text_height = sum(line_heights) + self.layout.line_spacing * max(0, len(lines) - 1)
        
        # 计算图片高度
        if self.layout.auto_height:
            # 添加安全边距防止 emoji 被截断
            safe_margin = self.style.font_size // 2 if has_emoji else 0
            image_height = total_text_height + self.layout.padding[0] + self.layout.padding[2] + safe_margin
        else:
            image_height = self.layout.height
            if image_height is None:
                # 走到这里 Image.new 只会甩一句 "argument 2 must be int"，看不出是谁没填。
                raise ValueError("关掉了「自动计算高度」却没填画面高度：勾回自动高度，或给「高度」填一个数")
        
        # 创建透明图片
        image = Image.new("RGBA", (self.layout.width, image_height), (0, 0, 0, 0))
        
        # 计算起始 Y 坐标（考虑安全边距的影响）
        if self.layout.vertical_align == "top":
            current_y = self.layout.padding[0]
        elif self.layout.vertical_align == "center":
            content_height = total_text_height
            current_y = self.layout.padding[0] + (image_height - self.layout.padding[0] - self.layout.padding[2] - content_height) // 2
        else:
            current_y = image_height - self.layout.padding[2] - total_text_height
        
        # 绘制文本
        if use_pilmoji:
            self._draw_with_pilmoji(image, lines, line_widths, line_heights, current_y)
        else:
            self._draw_simple(image, lines, line_widths, line_heights, current_y)
        
        return image
    
    def _draw_with_pilmoji(self, image: Image.Image, lines: List[str], 
                           line_widths: List[int], line_heights: List[int], 
                           start_y: float) -> None:
        """使用 Pilmoji 绘制文本（支持 emoji），失败时回退到简单模式"""
        from pilmoji import Pilmoji
        
        content_width = self.layout.width - self.layout.padding[1] - self.layout.padding[3]
        color = self._parse_color(self.style.color)
        
        current_y = start_y
        
        try:
            with Pilmoji(image, source=_get_bootcdn_source()()) as pilmoji:
                for i, line in enumerate(lines):
                    if not line:
                        current_y += line_heights[i] + self.layout.line_spacing
                        continue
                    
                    line_width = line_widths[i]
                    line_height = line_heights[i]
                    
                    # 水平对齐
                    if self.layout.horizontal_align == "left":
                        x = self.layout.padding[3]
                    elif self.layout.horizontal_align == "center":
                        x = self.layout.padding[3] + (content_width - line_width) // 2
                    else:
                        x = self.layout.width - self.layout.padding[1] - line_width
                    
                    # 垂直对齐
                    # 与 _draw_simple 同理：行高是字形高度，但 pilmoji 的 y 是 ascender，
                    # 要扣掉该行 bbox 的顶部偏移，否则单行短文本会被裁掉上半截。
                    try:
                        _bbox = self.font.getbbox(line)
                        y = current_y - _bbox[1]
                    except Exception:
                        y = current_y
                    
                    # 绘制描边（如果启用）
                    if self.style.stroke_color and self.style.stroke_width > 0:
                        stroke_color = self._parse_color(self.style.stroke_color)
                        for angle in range(0, 360, 45):
                            dx = self.style.stroke_width * math.cos(math.radians(angle))
                            dy = self.style.stroke_width * math.sin(math.radians(angle))
                            # dx/dy 是带小数的八向偏移（45° 那四个是 0.707 倍）。pilmoji 把
                            # xy 标成 Tuple[int, int]，比 Pillow 自己窄（ImageDraw.text 收
                            # tuple[float, float]）；在这里取整会动描边形状，所以值原样传，
                            # 只在签名上把这条"标注窄于实现"说破。
                            pilmoji.text(cast(Tuple[int, int], (x + dx, y + dy)), line,
                                         fill=stroke_color, font=self.font)
                    
                    # 绘制文字
                    pilmoji.text(cast(Tuple[int, int], (x, y)), line, fill=color, font=self.font)
                    
                    current_y += line_height + self.layout.line_spacing
                    
        except Exception as e:
            # Pilmoji 绘制失败，回退到简单绘制（emoji 会显示为方框或留空）
            _logger.warning(f"Pilmoji drawing failed, fallback to simple mode: {e}")
            self._draw_simple(image, lines, line_widths, line_heights, start_y)
    
    def _draw_simple(self, image: Image.Image, lines: List[str], 
                     line_widths: List[int], line_heights: List[int], 
                     start_y: float) -> None:
        """简单绘制（不含 emoji）"""
        draw = ImageDraw.Draw(image)
        content_width = self.layout.width - self.layout.padding[1] - self.layout.padding[3]
        color = self._parse_color(self.style.color)
        
        current_y = start_y
        
        for i, line in enumerate(lines):
            if not line:
                current_y += line_heights[i] + self.layout.line_spacing
                continue
            
            line_width = line_widths[i]
            line_height = line_heights[i]
            
            # 水平对齐
            if self.layout.horizontal_align == "left":
                x = self.layout.padding[3]
            elif self.layout.horizontal_align == "center":
                x = self.layout.padding[3] + (content_width - line_width) // 2
            else:
                x = self.layout.width - self.layout.padding[1] - line_width
            
            y = current_y
            
            # 绘制描边
            if self.style.stroke_color and self.style.stroke_width > 0:
                self._draw_stroke(draw, line, x, y, self.font, 
                                 self.style.stroke_color, self.style.stroke_width)
            
            # 绘制文字
            # anchor="lt" 必要：行高是用 font.getbbox 的字形高度算的，而 PIL 预设
            # 以 ascender 为 y，字形顶部会往下偏移 bbox[1]，单行短文本（数字、
            # 大写英文）就会被画到图外，只剩下半截——看起来像字被「翻转」。
            draw.text((x, y), line, font=self.font, fill=color, anchor="lt")
            
            current_y += line_height + self.layout.line_spacing
    
    def _draw_stroke(self, draw: ImageDraw.ImageDraw, text: str, x: float, y: float, 
                     font: ImageFont.FreeTypeFont, stroke_color: str, stroke_width: int) -> None:
        """绘制文字描边"""
        color = self._parse_color(stroke_color)
        
        for angle in range(0, 360, 45):
            dx = stroke_width * math.cos(math.radians(angle))
            dy = stroke_width * math.sin(math.radians(angle))
            # 与正文一致用左上角对齐，否则描边会跟字错位
            draw.text((x + dx, y + dy), text, font=font, fill=color, anchor="lt")
    
    def _parse_color(self, color: str) -> Tuple[int, int, int, int]:
        """解析颜色字符串"""
        from PIL import ImageColor
        
        try:
            parsed = ImageColor.getcolor(color, "RGBA")
            # 模式固定为 RGBA → 返回必然是 4 元组。旧写法的 len==3 分支是死代码，
            # 却把 parsed 的推导类型搅成 int | tuple[int, ...]，于是 len()/解包/返回
            # 三处一起报错。这里按 4 元组取值，形状不对就退回白色。
            if not isinstance(parsed, tuple) or len(parsed) != 4:
                return (255, 255, 255, 255)
            return (parsed[0], parsed[1], parsed[2], parsed[3])
        except ValueError:
            return (255, 255, 255, 255)
    
    def render_to_file(self, text: str, output_path: str) -> str:
        """渲染并保存为文件"""
        image = self.render(text)
        _save_png_atomic(image, output_path)
        return output_path


# ============================================================================
# 便捷函数
# ============================================================================

def render_text_to_image(
    text: str,
    font_path: str,
    output_path: Optional[str] = None,
    font_size: int = 24,
    color: str = "#FFFFFF",
    stroke_color: Optional[str] = None,
    stroke_width: int = 2,
    width: int = 800,
    height: Optional[int] = 600,
    padding: Tuple[int, int, int, int] = (20, 20, 20, 20),
    line_spacing: int = 8,
    horizontal_align: str = "left",
    vertical_align: str = "top",
    auto_height: bool = True,
) -> Union[Image.Image, Tuple[Image.Image, str]]:
    """便捷函数：渲染文字为图片"""
    style = TextStyle(
        font_path,
        font_size,
        color,
        stroke_color,
        stroke_width,
    )
    
    layout = LayoutConfig(
        width,
        height,
        auto_height,
        padding,
        line_spacing,
        horizontal_align,
        vertical_align,
    )
    
    renderer = TextRenderer(style, layout)
    image = renderer.render(text)
    
    if output_path:
        # 保存第一次 render 的结果。render_to_file 会再 render 一遍，
        # 调用方每条文本等于白算一次换行、测量和绘制。
        _save_png_atomic(image, output_path)
        return image, output_path
    
    return image