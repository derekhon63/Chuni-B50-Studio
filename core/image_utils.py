"""卡片／成绩板出圖層（凍結倉庫 `utils/ImageUtils.py` 的 core 版）。

搬遷規則照交接檔 D6：
- UI 訊息（st.success／st.info／st.warning／st.error／st.toast）改走可選的
  `on_warning(level, message)` 回呼；沒有回呼時 warning／error 一律另外印 stderr。
- `st.session_state.render_error` 改由同一回呼以 level="error" 送出，不再寫全域狀態。
- 路徑不依賴 cwd：`assets/...`（字體、底圖、徽章、曲繪）錨在 `core.paths.APP_ROOT`，
  `music_datasets/...` 與存檔內相對路徑錨在 `core.paths.DATA_ROOT`。
  寫回存檔的 `full_image` 仍維持呼叫端給的相對形式，資料格式不變。
- 函式簽名除 `render_all_images` 追加可選 `on_warning` 外不變。
"""

import numpy as np
import hashlib, json, os, sys, tempfile, traceback
from typing import Optional
from PIL.Image import Resampling
from PIL import Image, ImageDraw, ImageFont
from core.image_common import file_stamp_ns as _file_stamp, save_png_atomic as _save_png_atomic
from core.page_utils import calculate_rating, parse_oped_text_markers
from core.paths import (
    is_artifact_valid,
    load_config,
    resolve_app_path,
    resolve_data_path,
    save_config,
)
from core.text_render import get_failed_emojis, render_text_to_image, resolve_text_style_params
from core.variables import image_root_path, ui_font_path, title_font_path, level_font_path, combo_img_path, font_path, REVERSE_LEVEL_LABELS, music_info_path

# `core.variables` 的值是相對 `./assets/...`、`./music_datasets/...`，舊版靠「啟動時 chdir 到
# 倉庫根」才成立。這裡一次性錨成絕對路徑，下面函式體維持原寫法，不再碰 cwd。
image_root_path = resolve_app_path(image_root_path)
ui_font_path = resolve_app_path(ui_font_path)
title_font_path = resolve_app_path(title_font_path)
level_font_path = resolve_app_path(level_font_path)
combo_img_path = resolve_app_path(combo_img_path)
font_path = resolve_app_path(font_path)
music_info_path = resolve_data_path(music_info_path)

# 曲庫資料（舊版是 cwd 相對 `music_datasets/...`）：錨在 DATA_ROOT，不靠 cwd。
_LEVEL_OVERRIDE_PATH = resolve_data_path(os.path.join("music_datasets", "level_override.json"))
_JP_SONGS_INFO_PATH = resolve_data_path(os.path.join("music_datasets", "jp_songs_info.json"))

# def get_splited_text(text, text_max_bytes=70):
#     """
#     将说明文本按照最大字节数限制切割成多行
    
#     Args:
#         text (str): 输入文本
#         text_max_bytes (int): 每行最大字节数限制（utf-8编码）
        
#     Returns:
#         str: 按规则切割并用换行符连接的文本
#     """
#     lines = []
#     current_line = ""
    
#     # 按现有换行符先分割
#     for line in text.split('\n'):
#         current_length = 0
#         current_line = ""
        
#         for char in line:
#             # 计算字符长度：中日文为2，其他为1
#             if '\u4e00' <= char <= '\u9fff' or '\u3040' <= char <= '\u30ff':
#                 char_length = 2
#             else:
#                 char_length = 1
            
#             # 如果添加这个字符会超出限制，保存当前行并重新开始
#             if current_length + char_length > text_max_bytes:
#                 lines.append(current_line)
#                 current_line = char
#                 current_length = char_length
#             else:
#                 current_line += char
#                 current_length += char_length
        
#         # 处理剩余的字符
#         if current_line:
#             lines.append(current_line)
    
#     return lines

# 文字允许的最大宽度：TextDraw 的默认值，也是存档里没配 maxWidth 时的取值。
DEFAULT_TEXT_MAX_WIDTH = 2000

# 默认模板右下「定数变动」面板。原底图把 CN/Mate 两枚 logo 烘死在像素里，
# 三服对比要用 content_base_versions.png（同尺寸，logo 区已清空）再按所选版本重画。
VERSION_COLUMN_LAYOUT_VERSION = 2  # 面板布局／動態版本 Logo 改動時 +1，讓舊底圖失效
VERSION_COLUMN_MANIFEST_NAME = "versions_manifest.json"
VERSION_PANEL_IMAGE_NAME = "content_base_versions.png"
VERSION_PANEL_LEFT = 1452
VERSION_PANEL_RIGHT = 1873
VERSION_PANEL_LOGO_TOP = 884
VERSION_PANEL_VALUE_Y = 1018
VERSION_LOGO_DIR = f"{image_root_path}/Base/content/versions"
VERSION_LOGO_FILES = {"CN": "cn.png", "JP": "jp.png", "INT": "int.png"}

# 文字/整图渲染指纹：目录存在、文件非空都不能证明图是最新的。
# 改文本、改样式、换底图都要让对应产物失效；版本号用于以后合并逻辑变化时整体作废。
IMAGE_RENDER_MANIFEST_NAME = "render_manifest.json"
IMAGE_RENDER_MANIFEST_VERSION = 1




def _notify(on_warning, level: str, message: str) -> None:
    """把原本直接打進 UI 的提示交給呼叫端；沒給回呼時 warning／error 一律印 stderr。

    level: "success" | "info" | "warning" | "error"。抽成一個函式而不是逐處 try/except，
    是為了讓回呼自己的例外有一致的處理（吞掉並印 stderr），不影響出圖。
    """
    if on_warning is not None:
        try:
            on_warning(level, message)
            return
        except Exception as exc:  # 回呼壞掉不能連帶讓出圖失敗
            print(f"[image_utils] on_warning 回呼失敗（已忽略）：{exc}", file=sys.stderr)
    if level in ("warning", "error"):
        print(f"[image_utils][{level}] {message}", file=sys.stderr)


def FrameLoader(level_index: int = 0):
    with Image.open(f"{image_root_path}/Frames/{level_index}.png") as _frame:
        return _frame.copy()

def LevelLoader(level: float, level_next: float = 0.0):
    # print(f"DEBUG: level={level}, type={type(level)}")
    # print(f"DEBUG: level_next={level_next}, type={type(level_next)}")
    # 0 才是缺失；1.0 是合法定数（曲库里确有 BASIC 1.0），不能一并当缺失
    lv = level if level > 0 else level_next
    __lv = str(lv)
    # 不再复写形参 level：它声明是 float，被改成字符串后既自相矛盾（78 行把它当
    # 文本传给 TextDraw），也丢掉了"传进来的等级"这个原始值。
    if '.' in __lv:
        level_str, decimai = __lv.split('.')
    else:
        level_str, decimai = __lv, '0'
    level_number_img = Image.new('RGBA', (108, 88), (0, 0, 0, 0))
    
    # 绘制数字
    level_number_img = TextDraw(level_number_img, level_str, (54, 46),
                                font_path=level_font_path,
                                font_size=60, font_color=(255, 255, 255))

    if int(decimai) >= 5:
        # 绘制加号
        level_number_img = TextDraw(level_number_img, '+', (92, 8),
                                    font_path=level_font_path,
                                    font_size=42, font_color=(255, 255, 255))

    return level_number_img


def _version_column_layout(count: int):
    """把「定数变动」面板宽度按版本数量等分，返回每列中心与列宽。"""
    count = max(1, min(count, 3))
    width = VERSION_PANEL_RIGHT - VERSION_PANEL_LEFT
    column_width = width / count
    centers = [int(VERSION_PANEL_LEFT + column_width * (i + 0.5)) for i in range(count)]
    return centers, column_width


def positive_constant(value) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    # 定数最小 1.0；0.x 只可能是坏数据（国际服库实际出现过 0.3）
    return parsed if parsed >= 1.0 else None


def _next_version_tag() -> str:
    """init 模板定數變動標籤：優先取 sheet_sync_meta 的日服版本縮寫（如 Mate+），缺則 NEXT。"""
    try:
        from core import sheet_constant_sync

        ver = str((sheet_constant_sync.read_sheet_sync_meta() or {}).get("jp_version") or "").strip()
        if ver:
            return ver.replace(" PLUS", "+").replace(" Plus", "+").replace(" plus", "+")
    except Exception:
        pass
    return "NEXT"


def _resolve_version_logo(key: str) -> str:
    """依目前同步到的區服版本號動態選對應 Logo（如 JP Mate Plus → 25500.png）；找不到退回靜態圖。"""
    region = str(key or "").strip().upper()
    meta_field = {"JP": "jp_version", "INT": "int_version"}.get(region)
    if meta_field:
        try:
            from core import data_utils, sheet_constant_sync

            meta = sheet_constant_sync.read_sheet_sync_meta() or {}
            ver_name = str(meta.get(meta_field) or "").strip()
            if ver_name:
                info = data_utils.CHUNIREC_VERSION_TO_INFO.get(ver_name)
                if info is None:
                    norm = ver_name.lower()
                    info = next(
                        (v for k, v in data_utils.CHUNIREC_VERSION_TO_INFO.items()
                         if k.lower() == norm),
                        None,
                    )
                if info:
                    candidate = f"{info[0]}.png"
                    if is_artifact_valid(os.path.join(VERSION_LOGO_DIR, candidate)):
                        return candidate
        except Exception:
            pass
    return VERSION_LOGO_FILES.get(region) or ""


def _current_version_logos(versions) -> dict:
    return {str(v): _resolve_version_logo(str(v)) for v in (versions or []) if v}


def _draw_version_logo(image: Image.Image, key: str, center_x: int,
                       logo_height: int, max_logo_width: int, current_color,
                       box_top: int = VERSION_PANEL_LOGO_TOP) -> None:
    """在指定欄中心畫單枚版本 Logo（於 box_top..box_top+logo_height 內垂直置中）；缺圖退回文字縮寫。"""
    logo_drawn = False
    logo_name = _resolve_version_logo(str(key))
    if logo_name:
        logo_path = os.path.join(VERSION_LOGO_DIR, logo_name)
        if is_artifact_valid(logo_path):
            try:
                with Image.open(logo_path) as source:
                    logo = source.convert("RGBA")
                scale = min(logo_height / logo.height, max_logo_width / logo.width)
                logo = logo.resize(
                    (max(1, round(logo.width * scale)), max(1, round(logo.height * scale))),
                    Resampling.LANCZOS,
                )
                y = box_top + max(0, (logo_height - logo.height) // 2)
                image.alpha_composite(logo, (center_x - logo.width // 2, y))
                logo_drawn = True
            except Exception:
                logo_drawn = False
    if not logo_drawn:
        TextDraw(image, str(key), (center_x, box_top + logo_height // 2),
                 font_path=title_font_path, font_size=24,
                 font_color=current_color, h_align="center")


def version_selection_changed(image_dir: str, versions) -> bool:
    """当前版本组合或對應版本 Logo 是否需要重画成绩板；没有清单时只在启用三服时强制。"""
    manifest_path = os.path.join(image_dir, VERSION_COLUMN_MANIFEST_NAME)
    current = [v for v in (versions or []) if v][:3]
    if not os.path.exists(manifest_path):
        return bool(current)
    try:
        manifest = load_config(manifest_path)
    except Exception:
        return bool(current)
    if not isinstance(manifest, dict):
        return bool(current)
    stored_versions = manifest.get('versions')
    last_versions = [str(v) for v in stored_versions] if isinstance(stored_versions, list) else []
    return (current != last_versions
            or manifest.get('layout') != VERSION_COLUMN_LAYOUT_VERSION
            or manifest.get('logos') != _current_version_logos(current))


def save_version_selection(image_dir: str, versions) -> None:
    current = [v for v in (versions or []) if v][:3]
    save_config(os.path.join(image_dir, VERSION_COLUMN_MANIFEST_NAME), {
        "versions": current,
        "layout": VERSION_COLUMN_LAYOUT_VERSION,
        "logos": _current_version_logos(current),
    })


def draw_version_columns(image: Image.Image, versions: list, levels: dict,
                         current_color, next_color) -> Image.Image:
    """在面板里等宽画各版本的 logo 与定数。

    第一列是基准版本，其余列与基准比较；缺定数写 --，缺 logo 退回文本缩写。
    不画 CN/INT/JP 字符标记——logo 本身已经表达版本。
    """
    versions = [v for v in (versions or []) if v][:3]
    if not versions:
        return image
    centers, column_width = _version_column_layout(len(versions))
    base_level = positive_constant(levels.get(versions[0]))
    if len(versions) >= 3:
        logo_box_top, logo_height = 896, 76
        max_logo_width = max(1, int(column_width - 10))
    else:
        logo_box_top, logo_height = 888, 98
        max_logo_width = max(1, int(column_width - 12))
    value_size = {1: 45, 2: 42, 3: 36}.get(len(versions), 34)

    for index, key in enumerate(versions):
        center_x = centers[index]
        _draw_version_logo(image, str(key), center_x, logo_height, max_logo_width,
                           current_color, box_top=logo_box_top)

        level_value = positive_constant(levels.get(key))
        if level_value is None:
            text = "--"
        elif index == 0:
            text = f"{level_value:.1f}→"
        elif base_level is None:
            text = f"{level_value:.1f}"
        else:
            arrow = "↑" if level_value > base_level else "↓" if level_value < base_level else "→"
            text = f"{level_value:.1f}{arrow}"
        TextDraw(image, text, (center_x, VERSION_PANEL_VALUE_Y),
                 font_path=title_font_path, font_size=value_size,
                 font_color=next_color if index else current_color,
                 h_align="center", max_width=int(column_width) - 6)

    return image


def ScoreLoader(score: int = 0):
    if score < 0 or score > 1010000:
        raise ValueError("分数无效")
 
    score_str_formatted = f"{score:,}"
    score_number_img = Image.new('RGBA', (420, 100), (0, 0, 0, 0))
    
    # 计算总宽度实现右对齐
    total_width = 0
    digit_size = (50, 80)
    comma_size = (50, 72)
    for char in score_str_formatted:
        if char == ',':
            total_width += comma_size[0] // 2
        else:
            total_width += digit_size[0]

    # 从右侧开始绘制
    current_x = 420 - total_width
    for char in score_str_formatted:
        if char == ',':
            image_path = f"{image_root_path}/Numbers/AchievementNumber/comma.png"
            char_width = comma_size[0] // 2
        else:
            image_path = f"{image_root_path}/Numbers/AchievementNumber/{char}.png"
            char_width = digit_size[0]

        try:
            with Image.open(image_path) as char_img:
                # 确保图像是 RGBA 模式
                if char_img.mode != 'RGBA':
                    char_img = char_img.convert('RGBA')
                
                # 将图片缩放到指定大小
                if char == ',':
                    char_img = char_img.resize(comma_size, Resampling.LANCZOS)
                else:
                    char_img = char_img.resize(digit_size, Resampling.LANCZOS)
                
                char_y = 28 if char == ',' else 4
                
                # ========== 修改这里：只调整逗号的 X 偏移 ==========
                if char == ',':
                    comma_x_offset = -12  # 向左偏移3px，根据需要调整
                    paste_x = current_x + comma_x_offset
                else:
                    paste_x = current_x
                    
                # 正确使用 paste：第三个参数是蒙版（alpha通道）
                score_number_img.paste(char_img, (paste_x, char_y), char_img)
                current_x += char_width
        except Exception as e:
            raise RuntimeError(f"加载分数素材 {char!r} 失败（{image_path}）") from e
            
    return score_number_img

def RatingLoader(rating: float):
    if rating < 0:
        raise ValueError("Rating 无效")
    
    # 按数值选择图像样式
    if rating >= 17:
        digit_style = "ex_rainbow"
    elif rating >= 16:
        digit_style = "rainbow"
    else:
        digit_style = "gold"
    
    ra_number_formatted = f"{rating:.2f}"
    ra_number_img = Image.new('RGBA', (160, 50), (0, 0, 0, 0))
    
    # 计算总宽度实现居中对齐
    total_width = 0
    digit_size = (35, 48)
    dot_size = (33, 45)

    for char in ra_number_formatted:
        if char == '.':
            total_width += dot_size[0] // 2
        else:
            total_width += digit_size[0]
    
    current_x = (160 - total_width) // 2
    for char in ra_number_formatted:
        if char == '.':
            image_path = f"{image_root_path}/Numbers/RatingNumber/{digit_style}/dot.png"
            char_width = dot_size[0] // 2
            char_y = 8
        else:   
            image_path = f"{image_root_path}/Numbers/RatingNumber/{digit_style}/{char}.png"
            char_width = digit_size[0]
            char_y = 0
        
        try:
            with Image.open(image_path) as char_img:
                # 确保图像是 RGBA 模式
                if char_img.mode != 'RGBA':
                    char_img = char_img.convert('RGBA')
                
                if char == '.':
                    char_img = char_img.resize(dot_size, Resampling.LANCZOS)
                else:
                    char_img = char_img.resize(digit_size, Resampling.LANCZOS)
                
                # 正确使用 paste
                ra_number_img.paste(char_img, (current_x, char_y), char_img)
                current_x += char_width
        except Exception as e:
            raise RuntimeError(f"加载 Rating 素材 {char!r} 失败（{image_path}）") from e

    return ra_number_img  # 修正：在循环结束后返回
        
def ComboStatusLoader(combo_status: str = "", score: int = 0):
    if not combo_status:
        return Image.new('RGBA', (80, 80), (0, 0, 0, 0))
    badge = '13' if combo_status == 'alljustice' and score == 1010000 else \
            '12' if combo_status == 'alljustice' else \
            '11' if combo_status == 'fullcombo' else None
    if badge is None:
        # 无法识别的取值不能返回 None：调用方会直接 .resize()，报错会和真实原因无关
        raise ValueError(f"未知的 Combo 类型: {combo_status!r}（可选：''、fullcombo、alljustice）")
    with Image.open(f"{combo_img_path}/{badge}.png") as _comboStatus:
        return _comboStatus.copy()


def ChainStatusLoader(chain_status: str = ""):
    if not chain_status:
        return Image.new('RGBA', (80, 80), (0, 0, 0, 0))
    badge = '22' if chain_status == 'fullchain2' else \
            '21' if chain_status == 'fullchain' else None
    if badge is None:
        raise ValueError(f"未知的 Chain 类型: {chain_status!r}（可选：''、fullchain、fullchain2）")
    with Image.open(f"{combo_img_path}/{badge}.png") as _chainStatus:
        return _chainStatus.copy()


def TextDraw(image, text: str = "", pos: tuple = (0, 0), offset: tuple = (0, 0),
             max_width: int = DEFAULT_TEXT_MAX_WIDTH,
                 font_path=None, font_size=32, font_color=(255, 255, 255), h_align: str = "center"):
        """
        绘制文本，若超出最大宽度则缩小字体直至适配

        Args:
            image (PIL.Image): 目标图像
            text (str): 要绘制的文本
            pos (tuple): 基准位置 (x, y)。水平含义由 h_align 决定:
                         h_align = 'left'  -> pos 作为文本左边界
                         h_align = 'center'-> pos 作为文本水平中心
                         h_align = 'right' -> pos 作为文本右边界
                         垂直方向始终居中
            offset (tuple): 相对于基准位置的偏移量 (x_offset, y_offset)
            max_width (int): 最大允许宽度
            font_path (str): 字体文件路径
            font_size (int): 初始字体大小
            font_color (tuple): 字体颜色 (R, G, B)
            h_align (str): 水平对齐方式: 'left' | 'center' | 'right'
        """

        # 转换 font_color 为元组
        if isinstance(font_color, list):
            font_color = tuple(font_color)

        # 载入文字元素
        Draw = ImageDraw.Draw(image)
        if not font_path:
            font_path = ui_font_path

        # 校验对齐
        if h_align not in ("left", "center", "right"):
            raise ValueError(f"h_align 必须为 'left' | 'center' | 'right', 当前: {h_align}")

        # 动态调整字体大小以适配最大宽度
        Font = ImageFont.truetype(font_path, font_size)
        Bbox = Draw.textbbox((0, 0), text, font=Font)
        text_width = Bbox[2] - Bbox[0]

        while text_width > max_width and font_size > 10:
            font_size -= 1
            Font = ImageFont.truetype(font_path, font_size)
            Bbox = Draw.textbbox((0, 0), text, font=Font)
            text_width = Bbox[2] - Bbox[0]
        text_height = Bbox[3] - Bbox[1]
        # 计算水平起点
        if h_align == "left":
            x = pos[0] + offset[0]
        elif h_align == "center":
            x = pos[0] - text_width // 2 + offset[0]
        else:  # right
            x = pos[0] - text_width + offset[0]
        # 垂直始终居中
        y = pos[1] - text_height // 2 + offset[1]
        text_pos = (x, y)
        Draw.text(text_pos, text, fill=font_color, font=Font)
        return image

# ===== ra16 主题：复刻 PSD 分表格式 =====
# 与 default/init 的根本差别：整套底板（白底视频框 + 右侧评论框 + 品红曲目条 + 薄荷分数条）
# 已经烘进 content_base.png，代码只把文字贴到从 PSD 逐层量出来的基线上。
RA16_FONT_FILE = "SOURCEHANSANSSC-BOLD.OTF"
RA16_DIFF_NAMES = ("BASIC", "ADVANCED", "EXPERT", "MASTER", "ULTIMA")
RA16_SCORE_SIZE = 92
RA16_RATING_SIZE = 92
RA16_SUFFIX_SIZE = 56
RA16_LABEL_SIZE = 20
RA16_LABEL_COLOR = (132, 138, 152)
# 难度配色沿用街机那边的语义：底绿 / 进阶橙 / 专家红 / 大师紫 / 究极深墨
RA16_DIFF_COLORS = {
    "BASIC": (109, 201, 109),
    "ADVANCED": (242, 160, 61),
    "EXPERT": (240, 90, 90),
    "MASTER": (178, 115, 216),
    "ULTIMA": (59, 59, 79),
}
RA16_FC_COLOR = (76, 175, 80)      # 全连接：绿
RA16_AJ_COLOR = (232, 178, 58)     # 全 justice：金

def _ra16_text(image, text, x, baseline, font_file, font_size, color,
               h_align="left", max_width=None):
    """按基线排字。TextDraw 是"垂直居中"语义，贴不上 PSD 里量出来的基线，
    而且它会把整块文字在垂直方向居中，字号一换就整体漂移。"""
    if not text:
        return image
    draw = ImageDraw.Draw(image)
    font_size = max(10, int(font_size))
    font = ImageFont.truetype(font_file, font_size)
    box = draw.textbbox((0, 0), text, font=font)
    width = box[2] - box[0]
    while max_width and width > max_width and font_size > 10:
        font_size -= 1
        font = ImageFont.truetype(font_file, font_size)
        box = draw.textbbox((0, 0), text, font=font)
        width = box[2] - box[0]
    if h_align == "center":
        left = x - width // 2
    elif h_align == "right":
        left = x - width
    else:
        left = x
    draw.text((left, baseline - box[3]), text, fill=tuple(color), font=font)
    return image

def _ra16_slots(draw, text, font, digit_adv):
    """每个字符占的宽度：数字统一用一个字宽（齐宽），其他字符用自己的墨宽。"""
    slots = []
    for ch in text:
        if ch.isdigit():
            slots.append(digit_adv)
        else:
            box = draw.textbbox((0, 0), ch, font=font)
            slots.append(max(box[2] - box[0], digit_adv * 0.35))
    return slots


def _ra16_label(image, text, x, baseline, font_file, size, color, spacing=0.42):
    """小标（SCORE / RATING）：字距拉开、整体居中。"""
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_file, size)
    step = size * (0.55 + spacing)
    total = step * (len(text) - 1)
    cursor = x - total / 2
    for ch in text:
        box = draw.textbbox((0, 0), ch, font=font)
        draw.text((cursor - (box[2] - box[0]) / 2 - box[0], baseline - box[3]),
                  ch, font=font, fill=tuple(color))
        cursor += step
    return image


def _ra16_tabular(image, text, x, baseline, font_file, size, color):
    """把一串数字按固定字宽居中画出去。

    比例宽度下 1 只有 7 的一半宽，两行数字的左右边缘每次都不一样，
    看着像没对齐；PSD 里这两行是齐宽的。
    """
    if not text:
        return image
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_file, size)
    digit_adv = max(font.getlength(ch) for ch in "0123456789")
    slots = _ra16_slots(draw, text, font, digit_adv)
    total = sum(slots)
    cursor = x - total / 2
    for ch, slot in zip(text, slots):
        box = draw.textbbox((0, 0), ch, font=font)
        glyph_w = box[2] - box[0]
        draw.text((cursor + (slot - glyph_w) / 2 - box[0], baseline - box[3]),
                  ch, font=font, fill=tuple(color))
        cursor += slot
    return image


def _ra16_rating_line(image, value_text, suffix, x, baseline, font_file, size,
                      suffix_size, color, suffix_color=None):
    """单曲 RA 那一行：数值齐宽居中，FC/AJ 用小一号字贴在右侧同一基线。

    PSD 里是「15.80 FC」而不是「15.80(FC)」——括号会让第二行比第一行长，
    整块看起来往右栽。
    """
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_file, size)
    digit_adv = max(font.getlength(ch) for ch in "0123456789")
    slots = _ra16_slots(draw, value_text, font, digit_adv)
    num_w = sum(slots)

    gap = 0
    suf_w = 0
    sfont = None
    if suffix:
        sfont = ImageFont.truetype(font_file, suffix_size)
        gap = int(size * 0.14)
        sb = draw.textbbox((0, 0), suffix, font=sfont)
        suf_w = sb[2] - sb[0]

    cursor = x - (num_w + gap + suf_w) / 2
    for ch, slot in zip(value_text, slots):
        box = draw.textbbox((0, 0), ch, font=font)
        glyph_w = box[2] - box[0]
        draw.text((cursor + (slot - glyph_w) / 2 - box[0], baseline - box[3]),
                  ch, font=font, fill=tuple(color))
        cursor += slot
    if suffix:
        cursor += gap
        sb = draw.textbbox((0, 0), suffix, font=sfont)
        draw.text((cursor - sb[0], baseline - sb[3]), suffix, font=sfont,
                  fill=tuple(suffix_color or color))
    return image


def _render_ra16_board(record_detail, style_config):
    """ra16 成绩板：底图 + 排名 / 曲名 / 难度定数 / 游玩次数 / 分数 / 单曲 RA。"""
    base_path = os.path.join(f"{image_root_path}/Base/content/ra16", "content_base.png")
    if not is_artifact_valid(base_path):
        raise FileNotFoundError(f"ra16 主题底图不存在：{base_path}")
    with Image.open(base_path) as base_image:
        image = base_image.convert("RGBA")
    if image.size != (1920, 1080):
        raise ValueError(f"ra16 底图尺寸应为 1920×1080，实际 {image.size}：{base_path}")

    position = style_config['position']['image']
    size = style_config['size']
    color = style_config['color']
    max_width = style_config.get('maxWidth') or {}
    font_file = os.path.join(font_path, RA16_FONT_FILE)

    level_index = record_detail['level_index']
    if level_index not in range(len(RA16_DIFF_NAMES)):
        raise ValueError(f"未知的等级索引: {level_index!r}（可选：0-4）")

    # 排名
    clip_id_str = str(record_detail['clip_id'])
    is_other = clip_id_str.lower().startswith("other") or bool(record_detail.get("is_other_card"))
    idx = clip_id_str.split('_', 1)[1] if '_' in clip_id_str else "1"
    rank_text = "OTHER" if is_other else (str(int(idx)) if idx.isdigit() else idx)
    _ra16_text(image, rank_text, position['bestNum'][0], position['bestNum'][1],
               font_file, size['bestNum'], color['bestNum'], "center", max_width.get('bestNum'))

    # 游玩次数（无记录就不写，避免出现"游玩次数：None"）
    play_count = record_detail.get('play_count')
    if play_count not in (None, ''):
        _ra16_text(image, f"游玩次数：{play_count}",
                   position['playCount']['text'][0], position['playCount']['text'][1],
                   font_file, size['playCount'], color['playCount'], "right", max_width.get('playCount'))

    # 曲名
    _ra16_text(image, record_detail['song_name'], position['title'][0], position['title'][1],
               font_file, size['title'], color['title'], "left", max_width.get('title'))

    # 难度 / 定数（一行文字，不像 default 是底图徽章 + 两栏定数）
    difficulty = RA16_DIFF_NAMES[level_index]
    level_value = float(record_detail.get('level') or 0.0)
    # 存档自带的分服定数优先；仅当定数缺失时才用 level_override.json 兜底
    if level_value <= 0:
        try:
            _ov_path = _LEVEL_OVERRIDE_PATH
            if os.path.exists(_ov_path):
                with open(_ov_path, encoding="utf-8") as _f:
                    _ov = json.load(_f)
                _v = (_ov.get(record_detail.get('song_name') or '') or {}).get(difficulty)
                if _v not in (None, ""):
                    level_value = float(_v)
        except Exception:
            pass
    level_text = f"{difficulty} / {level_value:.1f}" if level_value > 0 else difficulty
    diff_color = RA16_DIFF_COLORS.get(difficulty, color['level']['current'])
    _ra16_text(image, level_text, position['level']['current'][0], position['level']['current'][1],
               font_file, size['level'], diff_color, "left", max_width.get('title'))

    # 分数 + 单曲 RA（两行同一列、居中，数字齐宽；小标压在各行数字正上方）
    score_y = position['score'][1]
    rating_y = position['rating'][1]
    cap = int(RA16_SCORE_SIZE * 0.74)
    label_gap = 12
    _ra16_label(image, "SCORE", position['score'][0],
                score_y - cap - label_gap, font_file, RA16_LABEL_SIZE, RA16_LABEL_COLOR)
    _ra16_tabular(image, str(record_detail['score']), position['score'][0],
                  score_y, font_file, RA16_SCORE_SIZE, color['title'])

    full_combo = record_detail.get('full_combo') or ''
    if full_combo == 'alljustice':
        suffix = 'AJC' if record_detail['score'] == 1010000 else 'AJ'
    elif full_combo == 'fullcombo':
        suffix = 'FC'
    else:
        suffix = ''
    suffix_color = None
    if suffix in ('AJ', 'AJC'):
        suffix_color = RA16_AJ_COLOR
    elif suffix == 'FC':
        suffix_color = RA16_FC_COLOR
    _ra16_label(image, "RATING", position['rating'][0],
                rating_y - cap - label_gap, font_file, RA16_LABEL_SIZE, RA16_LABEL_COLOR)
    _ra16_rating_line(image, f"{float(record_detail['rating']):.2f}", suffix,
                      position['rating'][0], rating_y,
                      font_file, RA16_RATING_SIZE, RA16_SUFFIX_SIZE, color['title'], suffix_color)
    return image



# ===== mmj 主題（平面版，規格見 b30_mmj_layout_spec.md）=====
def _mmj_num_font():
    """数字/英文微标用 Bahnschrift（规格指定）；系统没有就退回 NimbusSanL。

    FOT_NewRodin 的字宽是 0.83em，Bahnschrift 是 0.55em——规格里的字号与最大宽度
    是按后者量的，用 NewRodin 会把分数撑爆一格。
    """
    candidates = [
        os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "bahnschrift.ttf"),
        os.path.join(font_path, "NimbusSanL-Bol.otf"),
        os.path.join(font_path, "FOT_NewRodin_Pro_EB.otf"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return os.path.join(font_path, "SOURCEHANSANSSC-BOLD.OTF")


MMJ_FONT_NUM = "FOT_NewRodin_Pro_EB.otf"
MMJ_FONT_CN = "SOURCEHANSANSSC-BOLD.OTF"
MMJ_TITLE_FLOOR = 41
MMJ_INK = (35, 42, 59)
MMJ_GREEN_LABEL = (78, 127, 53)
MMJ_MUTED = (133, 89, 108)
MMJ_SCORE_INK = (30, 38, 56)


_MMJ_FONT_CACHE = {}
_MMJ_FALLBACK_FONTS = (
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "segoeuib.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyhbd.ttc"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguisym.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msgothic.ttc"),
)


def _mmj_load_font_with_tofu(font_file: str, size: int):
    key = (font_file, int(size))
    cached = _MMJ_FONT_CACHE.get(key)
    if cached is not None:
        return cached
    f = ImageFont.truetype(font_file, int(size))
    tofu = bytes(f.getmask("\uffff"))
    _MMJ_FONT_CACHE[key] = (f, tofu)
    return f, tofu


def _mmj_resolve_char_font(ch: str, primary_font, primary_tofu: bytes, size: int):
    """主字型缺字（如思源黑缺希臘字母 ό / 特殊符號 ✪）時逐字切到系統補字型。"""
    if not ch or ch.isspace():
        return primary_font, False
    try:
        if bytes(primary_font.getmask(ch)) != primary_tofu:
            return primary_font, False
    except Exception:
        return primary_font, False

    for fb_path in _MMJ_FALLBACK_FONTS:
        if not os.path.exists(fb_path):
            continue
        try:
            fb_font, fb_tofu = _mmj_load_font_with_tofu(fb_path, size)
            if bytes(fb_font.getmask(ch)) != fb_tofu:
                return fb_font, True
        except Exception:
            continue
    return primary_font, False


def _mmj_spaced(draw, text, xy, size, color, font_file, anchor="lt", spacing=0.0):
    """逐字排版：anchor 支持 lt / mm / lm，spacing 是額外字距（像素），含缺字逐字兜底。"""
    sz = int(size)
    font, primary_tofu = _mmj_load_font_with_tofu(font_file, sz)
    char_fonts = [_mmj_resolve_char_font(c, font, primary_tofu, sz) for c in text]
    widths = [draw.textlength(c, font=cf) for c, (cf, _) in zip(text, char_fonts)]
    total = sum(widths) + spacing * max(0, len(text) - 1)
    box = draw.textbbox((0, 0), "国Ag", font=font)  # 取一個穩定高度基準
    if anchor[0] == "m":
        x = xy[0] - total / 2
    elif anchor[0] == "r":
        x = xy[0] - total
    else:
        x = xy[0]
    if anchor[1] == "m":
        cy = xy[1]
    elif anchor[1] == "b":
        cy = xy[1] - (box[3] - box[1]) / 2
    else:
        cy = xy[1] + (box[3] - box[1]) / 2

    # 整串共用一條基線：逐字按自身外框居中會把小數點、逗號這類貼底的字抬到行中
    y = cy - (box[1] + box[3]) / 2
    primary_ascent = font.getmetrics()[0]
    cursor = x
    for ch, w, (cf, is_fb) in zip(text, widths, char_fonts):
        if is_fb:
            fb_ascent = cf.getmetrics()[0]
            y_ch = y + (primary_ascent - fb_ascent)
        else:
            y_ch = y
        draw.text((cursor, y_ch), ch, font=cf, fill=tuple(color))
        cursor += w + spacing
    return total


def _mmj_number(draw, text, center_x, baseline, size, color, font_file, group_gap=0.0):
    """大數字：按基線對齊（SVG 的 y 就是基線），可選千分位分組。"""
    font = ImageFont.truetype(font_file, int(size))
    text = str(text)
    groups = [text[max(0, i - 3):i] for i in range(len(text), 0, -3)][::-1]
    widths = [[draw.textlength(c, font=font) for c in g] for g in groups]
    total = sum(sum(w) for w in widths) + group_gap * max(0, len(groups) - 1)
    cursor = center_x - total / 2
    for gi, (grp, ws) in enumerate(zip(groups, widths)):
        for ch, w in zip(grp, ws):
            bb = draw.textbbox((0, 0), ch, font=font)
            draw.text((cursor - bb[0], baseline - bb[3]), ch, font=font, fill=tuple(color))
            cursor += w
        if gi < len(groups) - 1:
            cursor += group_gap


MMJ_JACKET_CDN = "https://assets2.lxns.net/chunithm/jacket/{song_id}.png"
MMJ_SEGA_JP_JACKET_CDN = "https://new.chunithm-net.com/chuni-mobile/html/mobile/img/{img}.jpg"
MMJ_SEGA_INT_JACKET_CDN = "https://chunithm-net-eng.com/mobile/img/{img}.jpg"
DEFAULT_MIRROR_URL = "https://chuni-data-mirror.oss-cn-hongkong.aliyuncs.com/chunithm/"
MIRROR_URL_ENV = "CHUGEN_MIRROR_URL"


def _mirror_base_url():
    """读取当前镜像根地址；环境变量未设置走默认，设为空白则停用。"""
    raw = os.environ.get(MIRROR_URL_ENV, DEFAULT_MIRROR_URL)
    text = str(raw or "").strip()
    if not text:
        return ""
    return text if text.endswith("/") else text + "/"


def _mirror_jacket_url(img_hash):
    url_hash = str(img_hash or "").strip()
    if not url_hash:
        return None
    base = _mirror_base_url()
    if not base:
        return None
    return f"{base}jackets/{url_hash}.jpg"

_CHUNIREC_IMG_CACHE = None


def _resolve_chunirec_jacket_hash(song_id, song_name=None):
    """从 jp_songs_info.json 查找官方曲绘哈希 meta.img（供日/国际服新歌兜底抓取）。"""
    global _CHUNIREC_IMG_CACHE
    if _CHUNIREC_IMG_CACHE is None:
        import unicodedata
        by_idx = {}
        by_title = {}
        try:
            jp_path = _JP_SONGS_INFO_PATH
            if os.path.exists(jp_path):
                with open(jp_path, encoding="utf-8") as f:
                    for song in json.load(f) or []:
                        meta = song.get("meta") or {}
                        img = str(meta.get("img") or "").strip()
                        if not img:
                            continue
                        idx = str(meta.get("idx") or "").strip()
                        title = str(meta.get("title") or "").strip()
                        if idx:
                            by_idx[idx] = img
                        if title:
                            by_title[title] = img
                            by_title[unicodedata.normalize("NFKC", title).strip().lower()] = img
        except Exception:
            pass
        _CHUNIREC_IMG_CACHE = (by_idx, by_title)

    by_idx, by_title = _CHUNIREC_IMG_CACHE
    sid = str(song_id or "").strip()
    if sid and sid in by_idx:
        return by_idx[sid]
    if song_name:
        import unicodedata
        t = str(song_name).strip()
        return by_title.get(t) or by_title.get(unicodedata.normalize("NFKC", t).strip().lower())
    return None


def _mmj_fetch_jacket(song_id, dest_path, song_name=None):
    """从落雪公共资源 CDN 抓曲绘，缺失（如外服/Mate 新曲）时兜底官方 CHUNITHM-NET 图床。

    取不到就返回 False——出图不能因为网络挂掉而整批失败，白框照画。
    失败过会留一个 .missing 标记，同一首歌不在每次出图时重复请求。
    """
    marker = dest_path + ".missing"
    if os.path.exists(marker):
        return False
    if not song_id:
        return False

    img_hash = _resolve_chunirec_jacket_hash(song_id, song_name=song_name)
    candidates = []
    if img_hash:
        mirror_url = _mirror_jacket_url(img_hash)
        if mirror_url:
            candidates.append(mirror_url)
    candidates.append(MMJ_JACKET_CDN.format(song_id=song_id))
    if img_hash:
        candidates.append(MMJ_SEGA_JP_JACKET_CDN.format(img=img_hash))
        candidates.append(MMJ_SEGA_INT_JACKET_CDN.format(img=img_hash))

    import io
    import urllib.request
    last_exc = None
    for url in candidates:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chuni-B50-Studio/mmj"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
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
                data = resp.read()
            if len(data) < 2000:
                raise ValueError("too small")
            with Image.open(io.BytesIO(data)) as im:
                rgba = im.convert("RGBA")
                _save_png_atomic(rgba, dest_path)
            if os.path.exists(marker):
                try:
                    os.remove(marker)
                except OSError:
                    pass
            return True
        except Exception as exc:
            last_exc = exc

    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(str(last_exc))
    except OSError:
        pass
    return False

def _render_mmj_board(record_detail, style_config):
    """mmj 平面版：底圖已含所有裝飾與小標，程式只疊數字與曲目資料。"""
    base_path = os.path.join(f"{image_root_path}/Base/content/mmj", "content_base.png")
    if not is_artifact_valid(base_path):
        raise FileNotFoundError(f"mmj 主题底图不存在：{base_path}")
    with Image.open(base_path) as base_image:
        image = base_image.convert("RGBA")
    if image.size != (1920, 1080):
        raise ValueError(f"mmj 底图尺寸应为 1920×1080，实际 {image.size}：{base_path}")

    draw = ImageDraw.Draw(image)
    pos = style_config['position']['image']
    num_font = _mmj_num_font()
    cn_font = os.path.join(font_path, MMJ_FONT_CN)

    level_index = record_detail['level_index']
    if level_index not in range(len(RA16_DIFF_NAMES)):
        raise ValueError(f"未知的等级索引: {level_index!r}（可选：0-4）")

    clip_id = str(record_detail['clip_id'])
    is_new = clip_id.lower().startswith("new")
    is_other = clip_id.lower().startswith("other") or bool(record_detail.get("is_other_card"))
    idx = clip_id.split('_', 1)[1] if '_' in clip_id else "1"

    # A. 左下编号区
    if is_other:
        other_size = 60
        while other_size > 24:
            if draw.textlength("OTHER", font=ImageFont.truetype(num_font, int(other_size))) + 6.0 <= 240:
                break
            other_size -= 2
        _mmj_spaced(draw, "OTHER", (182, 945), other_size, (37, 48, 63), num_font, "mm", 1.5)
    else:
        _mmj_spaced(draw, "NEW" if is_new else "BEST", (182, 862.5), 21.6,
                    MMJ_GREEN_LABEL, num_font, "mm", 2.8)
        _mmj_number(draw, idx.zfill(2), 182, 999.4, 138.8, (37, 48, 63), num_font)

    # B. 曲目区
    title = record_detail.get('song_name') or ''
    title_font = os.path.join(font_path, MMJ_FONT_CN)
    TITLE_W = 501

    def tw(text, size):
        return draw.textlength(text, font=ImageFont.truetype(title_font, int(size)))

    def wrap(text, size, maxw):
        """先按空格断词，词本身超宽再按字符硬断。"""
        words, lines, cur = text.split(" "), [], ""
        for w in words:
            cand = (cur + " " + w).strip()
            if tw(cand, size) <= maxw or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        out = []
        for ln in lines:
            while tw(ln, size) > maxw:
                cut = len(ln)
                while cut > 1 and tw(ln[:cut], size) > maxw:
                    cut -= 1
                out.append(ln[:cut])
                ln = ln[cut:]
            out.append(ln)
        return [x for x in out if x]

    # 1 行放得下 → 65.6；否则在 2 行内挑最大字号（行高按 1.18 计，总高 ≤ 96）
    title_lines, title_size = [title], 65.6
    if tw(title, title_size) > TITLE_W:
        chosen = None
        for size in range(56, 33, -1):
            lines = wrap(title, size, TITLE_W)
            if len(lines) <= 2 and size * 1.18 * len(lines) <= 96:
                chosen = (lines, size)
                break
        if chosen:
            title_lines, title_size = chosen
        else:
            title_lines = wrap(title, 34, TITLE_W)[:2]
            title_size = 34
            if len(title_lines) == 2 and tw(title_lines[1] + "…", 34) <= TITLE_W:
                title_lines[1] += "…"

    line_h = title_size * 1.18
    y0 = 900 - (len(title_lines) - 1) * line_h / 2
    for i, line in enumerate(title_lines):
        _mmj_spaced(draw, line, (577.5, y0 + i * line_h), title_size, MMJ_INK, title_font, "lm", -0.5)

    difficulty = RA16_DIFF_NAMES[level_index]
    chip_color = (143, 68, 204) if difficulty == "MASTER" else RA16_DIFF_COLORS.get(difficulty, (143, 68, 204))
    draw.rounded_rectangle([577.5, 954.4, 577.5 + 142.5, 954.4 + 48.8], radius=7.5, fill=chip_color + (255,))
    _mmj_spaced(draw, difficulty, (648.8, 979.8), 24, (255, 255, 255), os.path.join(font_path, "FOT_NewRodin_Pro_EB.otf"), "mm", 1.2)

    level_value = float(record_detail.get('level') or 0.0)
    # 存档自带的分服定数优先；仅当定数缺失时才用 level_override.json 兜底
    if level_value <= 0:
        try:
            _ov_path = _LEVEL_OVERRIDE_PATH
            if os.path.exists(_ov_path):
                with open(_ov_path, encoding="utf-8") as _f:
                    _ov = json.load(_f)
                _v = (_ov.get(record_detail.get('song_name') or '') or {}).get(difficulty)
                if _v not in (None, ""):
                    level_value = float(_v)
        except Exception:
            pass
    if level_value > 0:
        _mmj_spaced(draw, f"{level_value:.1f}", (738.8, 983.8), 45, MMJ_INK, num_font, "lm", 0)

    play_count = record_detail.get('play_count')
    if play_count not in (None, ''):
        _mmj_spaced(draw, "游玩次数", (881.3, 983.8), 25.3, MMJ_MUTED, cn_font, "lm", 0)
        _mmj_spaced(draw, str(play_count), (997.5, 983.8), 45, MMJ_INK, num_font, "lm", 0)

    # C. 右下分数区
    _mmj_number(draw, str(record_detail['score']), 1650.9, 920.6, 93.8, MMJ_SCORE_INK, num_font, 16)

    # 曲目版本 logo：以 chunirec（jp_songs_info）查「这首歌的版本号」找图
    # （versions/{version}.png，例：20500 = HERA 那一期）；没有图就画版本名文字，
    # 连版本名都没有就留空。不再拿區服圖／custom.png 兜底——版本 logo 素材本来就
    # 不好找，垫一张不是这首曲子的版本图只会误导。
    logo_dir = os.path.join(f"{image_root_path}/Base/content/versions")
    show_version_logo = bool(style_config.get("showVersionLogo", True))
    song_version = None
    version_title = ""
    try:
        # 保持函式內延遲 import：DataUtils 反向依賴本模組，模組層互 import 會成環。
        from core.data_utils import resolve_song_version_info
        song_version, version_title = resolve_song_version_info(record_detail.get('song_name') or '')
    except Exception:
        song_version = None
        version_title = ""

    fc_status = str(record_detail.get('full_combo') or '').lower()
    if fc_status == 'alljustice':
        combo_badge = (
            ("AJ CRITICAL", (224, 92, 136))
            if int(record_detail.get('score') or 0) == 1010000
            else ("ALL JUSTICE", (218, 146, 36))
        )
    elif fc_status == 'fullcombo':
        combo_badge = ("FULL COMBO", (52, 168, 138))
    else:
        combo_badge = None
    has_combo_badge = combo_badge is not None

    def _composite_version_logo(canvas: Image.Image, path: str, badge_present: bool) -> None:
        with Image.open(path) as raw_logo:
            logo = raw_logo.convert("RGBA")
            bbox = logo.getbbox()
            if bbox:
                logo = logo.crop(bbox)
            max_w = 212.0 if badge_present else 232.0
            max_h = 94.0 if badge_present else 116.0
            center_y = 928.0 if badge_present else 950.0
            scale = min(max_w / max(logo.width, 1), max_h / max(logo.height, 1), 1.15)
            new_w = max(1, int(round(logo.width * scale)))
            new_h = max(1, int(round(logo.height * scale)))
            if new_w != logo.width or new_h != logo.height:
                logo = logo.resize((new_w, new_h), Resampling.LANCZOS)
            dest_x = int(round(1226.3 - new_w / 2))
            dest_y = int(round(center_y - new_h / 2))
            canvas.alpha_composite(logo, (dest_x, dest_y))

    if show_version_logo:
        ver_logo = os.path.join(logo_dir, f"{song_version}.png") if song_version else ""
        if ver_logo and is_artifact_valid(ver_logo):
            _composite_version_logo(image, ver_logo, has_combo_badge)
        elif version_title:
            _fs = 26
            _font = ImageFont.truetype(cn_font, _fs)
            while draw.textlength(version_title, font=_font) > 232 and _fs > 12:
                _fs -= 1
                _font = ImageFont.truetype(cn_font, _fs)
            # 拆成两行：「CHUNITHM」小字 + 版本名大字，读起来像版标，也对所有旧版本统一
            _brand, _, _rest = version_title.partition(" ")
            _dy = -18 if has_combo_badge else 0
            if _brand.upper() == "CHUNITHM" and _rest:
                _mmj_spaced(draw, "CHUNITHM", (1226.3, 906 + _dy), 18, (176, 132, 150), cn_font, "mm", 2.2)
                _fs2 = 32
                _f2 = ImageFont.truetype(cn_font, _fs2)
                while draw.textlength(_rest, font=_f2) > 232 and _fs2 > 14:
                    _fs2 -= 1
                    _f2 = ImageFont.truetype(cn_font, _fs2)
                _mmj_spaced(draw, _rest, (1226.3, 944 + _dy), _fs2, (154, 101, 123), cn_font, "mm", 1.0)
            else:
                _mmj_spaced(draw, version_title, (1226.3, 930 + _dy), _fs, (154, 101, 123), cn_font, "mm", 0.8)

    if combo_badge is not None:
        badge_text, badge_color = combo_badge
        bw, bh = 166, 36
        bx, by = 1226.3, 1012
        draw.rounded_rectangle(
            [bx - bw / 2, by - bh / 2, bx + bw / 2, by + bh / 2],
            radius=7.5,
            fill=(255, 255, 255, 245),
            outline=badge_color + (255,),
            width=3,
        )
        _mmj_spaced(
            draw,
            badge_text,
            (bx, by + 1),
            17.5,
            badge_color,
            os.path.join(font_path, "FOT_NewRodin_Pro_EB.otf"),
            "mm",
            0.6,
        )

    # 曲绘：assets/images/Base/content/mmj/jackets/{id}.png 或 {曲名}.png，缺图就留白框
    if style_config.get("showJacket", True):
        jacket = None
        jacket_dir = os.path.join(f"{image_root_path}/Base/content/mmj/jackets")
        for key in (str(record_detail.get('id') or ''), title):
            if not key:
                continue
            cand = os.path.join(jacket_dir, f"{key}.png")
            if is_artifact_valid(cand):
                jacket = cand
                break
        # 本地没有就去落雪公共 CDN（兜底官方 CHUNITHM-NET）抓一次并缓存；关掉 autoJacket 就不联网
        if not jacket and style_config.get("autoJacket", True):
            sid = record_detail.get('id')
            if sid not in (None, ""):
                cand = os.path.join(jacket_dir, f"{sid}.png")
                if _mmj_fetch_jacket(sid, cand, song_name=record_detail.get('song_name')) and is_artifact_valid(cand):
                    jacket = cand
        if jacket:
            with Image.open(jacket) as jk:
                jk = jk.convert("RGBA").resize((173, 173), Resampling.LANCZOS)
                mask = Image.new("L", (173, 173), 0)
                ImageDraw.Draw(mask).rounded_rectangle([0, 0, 172, 172], radius=15, fill=255)
                image.paste(jk, (371, 842), mask)
                # 3.75px 白描边
                ImageDraw.Draw(image).rounded_rectangle([371, 842, 371 + 173, 842 + 173], radius=15,
                                                        outline=(255, 255, 255, 255), width=4)
    _mmj_number(draw, f"{float(record_detail['rating']):.2f}", 1650.9, 1038.8, 82.5, MMJ_SCORE_INK, num_font)
    return image


# def generate_single_image(record_detail: dict, style_config: dict, output_path, prefix, index: int):
def generate_single_image(record_detail: dict, style_config: dict, output_path,
                          version_columns: Optional[list] = None,
                          version_levels: Optional[dict] = None):
    """
    生成单个 Best50 成绩记录图。

    Args:
        record_detail (dict): 成绩记录详情，包含以下字段：
            - song_name (str): 乐曲标题
            - level_index (int): 难度索引
            - score (int): 分数
            - rating (float): Rating值
            - full_combo (str): Combo 类型，可选：空、'fullcombo'、'alljustice'
            - full_chain (str): Chain 类型，可选：空、'fullchain'、'fullchain2'
            - play_count (int): 游玩次数，可选：空、（整数）游玩次数
            - clip_id (str): 标识符
            - level (float): 当前定数
            - level_next (float): 下版本定数
        style_config (dict): 元素坐标，用于读取 customization.json 文件
        output_path (str): 输出目录（相对路径锚在 core.paths.DATA_ROOT）
        version_columns (list | None): 三服对比的版本顺序（2-3 个）；None 保持旧两栏
        version_levels (dict | None): 各版本定数 {版本: 定数}，仅 version_columns 生效
        prefix (str): 文件名前缀(deprecated)
        index (int): 索引编号(deprecated)

    渲染失败时抛异常且不落盘：下游把"文件存在"当成"已生成"，写一张错误占位图会被永久当成成品。
    """
    # 輸出路徑不依賴 cwd：相對路徑錨在 DATA_ROOT（呼叫端給絕對路徑則原樣使用）。
    output_path = resolve_data_path(str(output_path))
    # 旧存档没有这些键：直接下标会让整张成绩板停在 KeyError。
    # 归一化一份副本，既不修改调用方的数据，也不用把下面每处下标都改写成 .get。
    record_detail = dict(record_detail)
    record_detail['song_name'] = record_detail.get('song_name') or ''
    record_detail['artist'] = record_detail.get('artist') or ''
    record_detail['full_combo'] = record_detail.get('full_combo') or ''
    record_detail['full_chain'] = record_detail.get('full_chain') or ''
    if record_detail.get('play_count') == '':
        record_detail['play_count'] = None
    # 定数从 1.0 起步，0/负数只可能是坏存档或旧版占位；和缺键一样按"缺失"处理，
    # 由另一个字段互补。两个都没有才落到 0.0，模板里会显示成 -- / 0.0。
    for level_field in ('level', 'level_next'):
        value = record_detail.get(level_field)
        if value in (None, ''):
            record_detail[level_field] = None
            continue
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            parsed = 0.0
        record_detail[level_field] = parsed if parsed > 0 else None
    if record_detail['level'] is None:
        record_detail['level'] = record_detail['level_next']
    if record_detail['level_next'] is None:
        record_detail['level_next'] = record_detail['level']
    jp_override = positive_constant((version_levels or {}).get("JP"))
    if jp_override is None:
        jp_override = positive_constant(record_detail.get("level_jp"))
    if jp_override is not None:
        record_detail['level_next'] = jp_override
    if record_detail['level'] is None:
        record_detail['level'] = 0.0
    if record_detail['level_next'] is None:
        record_detail['level_next'] = 0.0
    # 归一化后的类型收口：下面所有算术/LevelLoader 都用这两个 float，
    # 不再从 dict 里取出"可能是 None"的值。
    level_value = float(record_detail['level'] or 0.0)
    level_next_value = float(record_detail['level_next'] or 0.0)
    # 传了 2 个以上版本才启用三服面板；0/1 个版本保持旧的两栏布局
    version_columns = [v for v in (version_columns or []) if v][:3] or None
    if version_columns and not isinstance(version_levels, dict):
        version_levels = {}

    template = style_config['themes']
    position = style_config['position']['image']
    size = style_config['size']
    color = style_config['color']
    # 缺 maxWidth 的存档是真的存在（早期 customization.json 没这个键）。旧写法留 None，
    # 下面三处 max_width['title'] 直接 TypeError；改成空盒子 + .get()，取不到就是
    # None，与 TextDraw 的"不限宽"默认语义一致。
    max_width = style_config.get('maxWidth') or {}
    align = style_config['align']
    # 只允许一个下划线分隔符（对应 Best_xx 格式）
    prefix, index = record_detail['clip_id'].split('_', 1)
    try:
        if template in ("default", "custom_default"):
            if record_detail['level_index'] not in range(0, 5):
                raise ValueError(f"未知的等级索引: {record_detail['level_index']!r}（可选：0-4）")
            panel_base_path = os.path.join(
                f"{image_root_path}/Base/content/default", VERSION_PANEL_IMAGE_NAME)
            use_dynamic_default_logos = False
            if version_columns:
                image_base_path = panel_base_path
                if not is_artifact_valid(image_base_path):
                    raise FileNotFoundError(f"三服对比底图不存在：{image_base_path}")
            elif is_artifact_valid(panel_base_path):
                image_base_path = panel_base_path
                use_dynamic_default_logos = True
            else:
                image_base_path = os.path.join(f"{image_root_path}/Base/content/default", "content_base.png")
            with Image.open(image_base_path) as background:
                background = background.convert("RGBA")
                if background.size != (1920, 1080):
                    raise ValueError(f"底图尺寸应为 1920×1080，实际 {background.size}：{image_base_path}")
                
                # 载入元素
                temp_img = Image.new('RGBA', background.size, (0, 0, 0, 0))
                
                # 边框
                # frame_pos = (65, 32)
                frame_pos = position['frame']
                frame = FrameLoader(record_detail['level_index'])
                # 确保frame是RGBA模式
                if frame.mode != 'RGBA':
                    frame = frame.convert('RGBA')
                temp_img.paste(frame, frame_pos, frame)
                
                # 等级
                # level_pos = (100, 884) # x 坐标 + 4（发现已偏移 4px）
                level_pos = position['level']['integer']
                badge_level = level_value
                if version_columns:
                    base_constant = positive_constant((version_levels or {}).get(version_columns[0]))
                    if base_constant is not None:
                        badge_level = base_constant
                level = LevelLoader(badge_level, level_next_value)
                if level.mode != 'RGBA':
                    level = level.convert('RGBA')
                temp_img.paste(level, level_pos, level)
                
                # 定数
                if version_columns:
                    temp_img = draw_version_columns(
                        temp_img, version_columns, version_levels or {},
                        color['level']['current'], color['level']['next'],
                    )
                else:
                    # cur_pos = (1562, 1018)
                    # next_pos = (1756, 1018)
                    cur_pos = position['level']['current']
                    next_pos = position['level']['next']
                    cur_color = color['level']['current']
                    next_color = color['level']['next']
                    if use_dynamic_default_logos:
                        centers, col_w = _version_column_layout(2)
                        max_w = max(1, int(col_w - 12))
                        _draw_version_logo(temp_img, "CN", centers[0], 98, max_w,
                                           cur_color, box_top=888)
                        _draw_version_logo(temp_img, "JP", centers[1], 98, max_w,
                                           cur_color, box_top=888)
                    cur_next_size = size['level']
                    cur_next_align = align['level']

                    cur_level = level_value
                    next_level = level_next_value
                    cur_text = f"{cur_level:.1f}"
                    if cur_level <= 0.0:
                        cur_text = "--"
                    temp_img = TextDraw(temp_img, cur_text, cur_pos,
                                        font_path=title_font_path,
                                        font_size=cur_next_size, font_color=cur_color, h_align=cur_next_align)

                    if cur_level <= 0:
                        next_text = f"{next_level:.1f}"
                    elif next_level > cur_level:
                        next_text = f"{next_level:.1f}" + "↑"
                    elif next_level < cur_level:
                        next_text = f"{next_level:.1f}" + "↓"
                    else:
                        next_text = f"{next_level:.1f}" + "→"
                    temp_img = TextDraw(temp_img, next_text, next_pos,
                                        font_path=title_font_path,
                                        font_size=cur_next_size, font_color=next_color, h_align=cur_next_align)
                
                # 分数
                # score_pos = (706, 958)
                score_pos = position['score']
                score = ScoreLoader(record_detail["score"])
                if score.mode != 'RGBA':
                    score = score.convert('RGBA')
                temp_img.paste(score, score_pos, score)

                # Rating
                # rating_pos = (1216, 980)
                rating_pos = position['rating']
                rating = RatingLoader(record_detail["rating"])
                if rating.mode != 'RGBA':
                    rating = rating.convert('RGBA')
                temp_img.paste(rating, rating_pos, rating)

                # Combo
                # combo_pos = (424, 971)
                combo_pos = position['combo']
                combo_status = ComboStatusLoader(record_detail['full_combo'], record_detail['score']).resize([243, 40], Resampling.LANCZOS)
                if combo_status.mode != 'RGBA':
                    combo_status = combo_status.convert('RGBA')
                temp_img.paste(combo_status, combo_pos, combo_status)

                # Chain
                # chain_pos = (423, 1015)
                chain_pos = position['chain']
                chain_status = ChainStatusLoader(record_detail['full_chain']).resize([243, 40], Resampling.LANCZOS)
                if chain_status.mode != 'RGBA':
                    chain_status = chain_status.convert('RGBA')
                temp_img.paste(chain_status, chain_pos, chain_status)

                # 标题
                # title_pos = (234, 876)
                title_pos = position['title']
                title_color = color['title']
                title_size = size['title']
                title_align = align['title']
                title_width = max_width.get('title') or DEFAULT_TEXT_MAX_WIDTH
                temp_img = TextDraw(temp_img, record_detail['song_name'], title_pos, max_width=title_width,
                                    font_path=title_font_path, font_size=title_size,
                                    font_color=title_color, h_align=title_align)
                
                # 曲师
                # artist_pos = (234, 936)
                artist_pos = position['artist']
                artist_color = color['artist']
                artist_size = size['artist']
                artist_align = align['artist']
                artist_width = max_width.get('artist') or DEFAULT_TEXT_MAX_WIDTH
                temp_img = TextDraw(temp_img, record_detail['artist'], artist_pos, max_width=artist_width,
                                    font_path=title_font_path, font_size=artist_size,
                                    font_color=artist_color, h_align=artist_align)
                
                # Best 序号
                # best_pos = (245, 1017)
                best_pos = position['bestNum']
                best_color = color['bestNum']
                best_size = size['bestNum']
                best_align = align['bestNum']
                best_width = max_width.get('bestNum') or DEFAULT_TEXT_MAX_WIDTH
                is_other = str(record_detail['clip_id']).lower().startswith("other") or bool(record_detail.get("is_other_card"))
                best_label = "OTHER" if is_other else f"{prefix} #{index}"
                temp_img = TextDraw(temp_img, best_label, best_pos, max_width=best_width,
                                    font_path=title_font_path, font_size=best_size,
                                    font_color=best_color, h_align=best_align)
                
                # 游玩次数
                if record_detail['play_count'] is not None:
                    PlayCount = int(record_detail['play_count'])
                else:
                    PlayCount = 0
                # 只有当游玩次数≥1时才显示
                if PlayCount >= 1:
                    # 载入游玩次数背景图标
                    # 素材在 assets/ 下：image_root_path 已錨在 APP_ROOT，不再拼進程 cwd
                    play_count_base_path = os.path.join(image_root_path, "Playcount", "PlayCountBase.png")
                    with Image.open(play_count_base_path) as play_count_base:
                        # play_count_base_pos = (1170, 840)
                        play_count_base_pos = position['playCount']['base']
                        if play_count_base.mode != 'RGBA':
                            play_count_base = play_count_base.convert('RGBA')
                        temp_img.paste(play_count_base, play_count_base_pos, play_count_base)
                    
                    # 绘制游玩次数文字
                    # text_central_pos = (1359, 865)
                    text_central_pos = position['playCount']['text']
                    
                    play_count_text = str(PlayCount)
                    play_count_color = color['playCount']
                    play_count_size = size['playCount']
                    play_count_align = align['playCount']
                    temp_img = TextDraw(temp_img, play_count_text, text_central_pos,
                                    font_path=title_font_path, font_size=play_count_size,
                                    font_color=play_count_color, h_align=play_count_align)
                
                # 将temp_img合成到background上
                background = Image.alpha_composite(background, temp_img)
        
        elif template in ("init", "custom_init"):
            CORNER_IMG_PATH = f"{image_root_path}/CornerMark.png"

            # （此函数只能调用微软字体库中的字体）
            def load_fonts(base_font: str, size: dict):
                config = {
                    'title': ('bd', size['title']), 'number': ('', size['number']), 'song_name': ('l', size['score']),
                    'level': ('l', size['level']), 'score': ('l', size['score']), 'rating': ('l', size['rating'])
                }
                
                fonts = {}
                # 循环变量改名：原先也叫 size，一进循环就把上面那个"各档字号字典"的参数
                # 顶替成了单个数字 —— 同一份 config 里 size['title'] 是数字、下一行的
                # size 又成了另一个数字，读的人要来回对齐才能确定拿到的是哪个。
                for key, (suffix, pt) in config.items():
                    font_path = f"{base_font}{suffix}.ttc"
                    fonts[key] = {
                        'path': font_path,
                        'size': pt,
                        'font': ImageFont.truetype(font_path, pt)
                    }
                
                return fonts

            def render_corner_logo(fonts, clip_id: str, color):
                corner = Image.open(CORNER_IMG_PATH).resize((125, 125))
                text_layer = Image.new("RGBA", corner.size, (0, 0, 0, 0))
                
                # 获取中心点坐标
                center_x = corner.width // 2
                center_y = corner.height // 2
                prefix, clip_number = clip_id.split("_", 1)
                is_other = prefix.lower() == "other" or bool(record_detail.get("is_other_card"))
                
                if not is_other:
                    # 绘制 prefix 文本（原偏移 -3, -52）
                    TextDraw(
                        text_layer,
                        prefix.upper(),
                        pos=(center_x - 3, center_y - 52),  # 应用偏移
                        font_path=fonts['title']['path'],  # 需要从ImageFont对象获取路径
                        font_size=fonts['title']['size'],
                        # font_color=(0, 0, 0),
                        font_color=color['title'],
                        h_align="center"
                    )
                
                # 绘制 clip_id 文本（原偏移 -1, -6）；OTHER 五字較寬，限寬置中避免超出 125px 角標框
                TextDraw(
                    text_layer,
                    "OTHER" if is_other else clip_number,
                    pos=(center_x - 1, center_y - 12 if is_other else center_y - 6),
                    font_path=fonts['number']['path'],
                    font_size=26 if is_other else fonts['number']['size'],
                    font_color=color['number'],
                    h_align="center",
                    max_width=104 if is_other else DEFAULT_TEXT_MAX_WIDTH,
                )
                
                return Image.alpha_composite(corner, text_layer)
            
            fonts = load_fonts("msyh", size)
            background_path = os.path.join(f"{image_root_path}/Base/content/init", f"{record_detail['level_index']}.png")
            with Image.open(background_path) as background:
                background = background.convert('RGBA')
                
                # 角标
                corner = render_corner_logo(fonts, record_detail['clip_id'], color)
                
                # 曲名图层
                name_layer = Image.new("RGBA", (1308, 143))
                name_center_x = name_layer.width // 2
                name_center_y = name_layer.height // 2
                
                TextDraw(
                    name_layer,
                    record_detail['song_name'],
                    pos=(name_center_x, name_center_y - 10),  # y_offset = -10
                    font_path=fonts['song_name']['path'],
                    font_size=fonts['song_name']['size'],
                    # font_color=(0, 0, 0),
                    font_color=color['title'],
                    h_align="center",
                    max_width=1000
                )
                
                # 等级图层
                level_layer = Image.new("RGBA", (1308, 83))
                level_center_x = level_layer.width // 2
                level_center_y = level_layer.height // 2
                
                difficulty_name = REVERSE_LEVEL_LABELS.get(record_detail['level_index'])
                if difficulty_name is None:
                    raise ValueError(
                        f"未知的等级索引: {record_detail['level_index']!r}（可选：0-4）"
                    )
                old_const = level_value
                new_const = level_next_value
                ver_tag = _next_version_tag()

                if new_const > old_const:
                    level_text = f"{difficulty_name} [{old_const:.1f} ↑ {new_const:.1f} ({ver_tag})]"
                elif new_const < old_const:
                    level_text = f"{difficulty_name} [{old_const:.1f} ↓ {new_const:.1f} ({ver_tag})]"
                else:
                    level_text = f"{difficulty_name} [{old_const:.1f}]"
                
                TextDraw(
                    level_layer,
                    level_text,
                    pos=(level_center_x, level_center_y - 20),  # y_offset = -20
                    font_path=fonts['level']['path'],
                    font_size=fonts['level']['size'],
                    # font_color=(0, 0, 0),
                    font_color=color['level'],
                    h_align="center"
                )
                
                # 分数图层
                score_layer = Image.new("RGBA", (437, 143))
                score_center_x = score_layer.width // 2
                score_center_y = score_layer.height // 2
                
                # score_text = f"{record_detail['score']}{dict(fullcombo='(FC)', alljustice='(AJ)').get(record_detail['full_combo'], '')}"
                
                score = record_detail['score']
                full_combo = record_detail['full_combo']

                # 根据条件确定后缀
                if full_combo == 'alljustice':
                    suffix = '(AJC)' if score == 1010000 else '(AJ)'
                elif full_combo == 'fullcombo':
                    suffix = '(FC)'
                else:
                    suffix = ''

                score_text = f"{score}{suffix}"
                
                TextDraw(
                    score_layer,
                    score_text,
                    pos=(score_center_x, score_center_y - 17),  # y_offset = -17
                    font_path=fonts['score']['path'],
                    font_size=fonts['score']['size'],
                    # font_color=(0, 0, 0),
                    font_color=color['score'],
                    h_align="center"
                )
                
                # Rating图层
                rating_layer = Image.new("RGBA", (437, 83))
                rating_center_x = rating_layer.width // 2
                rating_center_y = rating_layer.height // 2
                
                base_rating = f"{record_detail['rating']:.2f}"
                new_rating = calculate_rating(record_detail['score'], new_const)
                if new_const != old_const:
                    rating_text = f'{base_rating} → {new_rating:.2f} ({ver_tag})'
                else:
                    rating_text = base_rating
                
                TextDraw(
                    rating_layer,
                    rating_text,
                    pos=(rating_center_x, rating_center_y - 15),  # y_offset = -15
                    font_path=fonts['rating']['path'],
                    font_size=fonts['rating']['size'],
                    # font_color=(0, 0, 0),
                    font_color=color['rating'],
                    h_align="center"
                )
                
                # 合成图层
                # layers = [
                #     (name_layer, (59, 860)),
                #     (level_layer, (59, 1013)),
                #     (score_layer, (1420, 864)),
                #     (rating_layer, (1420, 1008)),
                #     (corner, (60, 875))
                # ]
                
                layers = [
                    (name_layer, position['title']),
                    (level_layer, position['level']),
                    (score_layer, position['score']),
                    (rating_layer, position['rating']),
                    (corner, position['combined'])
                ]
                
                for layer, position in layers:
                    background.paste(layer, position, layer)

        elif template in ("mmj", "custom_mmj"):
            background = _render_mmj_board(record_detail, style_config)

        elif template in ("ra16", "custom_ra16"):
            background = _render_ra16_board(record_detail, style_config)

        else:
            # themes 认不出来时原来会一路走到下面 background.save 才炸 UnboundLocalError
            # （"local variable 'background' referenced before assignment"），看不出是配置里
            # 那个模板名写错了。就地报错，口径同上面"未知的等级索引""底图尺寸不对"。
            raise ValueError(f"未知的主题模板【{template}】"
                             f"（可选：default / custom_default / init / custom_init / ra16 / custom_ra16 / mmj / custom_mmj）")

        _save_png_atomic(background, os.path.join(output_path, f"{prefix}_{index}.png"))
    except Exception as e:
        print(f"生成 {prefix} 第 {index} 张图像失败：{e}")
        print(traceback.format_exc())
        raise

def composite_overlay_images(canvas, overlay_images):
    """將 PS 式圖片圖層（位於文本前方）依歸一化座標與縮放比例合成到畫布上。"""
    if not overlay_images:
        return canvas
    from PIL import Image
    bg_w, bg_h = canvas.size
    for ov in overlay_images:
        ov_path = str(ov.get("path") or "")
        if not ov_path or not is_artifact_valid(ov_path):
            continue
        try:
            with Image.open(ov_path) as ov_file:
                ov_img = ov_file.convert("RGBA")
            scale = max(0.05, min(1.0, float(ov.get("scale", 0.25))))
            target_w = max(8, int(round(bg_w * scale)))
            target_h = max(8, int(round(ov_img.height * (target_w / max(1, ov_img.width)))))
            ov_img = ov_img.resize((target_w, target_h), Image.Resampling.LANCZOS)

            opacity = max(0.0, min(1.0, float(ov.get("opacity", 1.0))))
            if opacity < 0.999:
                r, g, b, a = ov_img.split()
                a = a.point(lambda px: int(px * opacity))
                ov_img = Image.merge("RGBA", (r, g, b, a))

            cx = float(ov.get("x", 0.5)) * bg_w
            cy = float(ov.get("y", 0.5)) * bg_h
            px = max(-target_w // 2, min(int(round(cx - target_w / 2)), bg_w - target_w // 2))
            py = max(-target_h // 2, min(int(round(cy - target_h / 2)), bg_h - target_h // 2))
            canvas.paste(ov_img, (px, py), ov_img)
        except Exception as exc:
            print(f"[composite_overlay_images] 跳過無效貼圖 {ov_path}: {exc}")
    return canvas


def render_all_images(video_config_file, style_config_file_path, save_paths, force_regen=False,
                      on_warning=None):
    """
    一键生成所有图片（文字图 + 完整背景图）

    Args:
        video_config_file: 视频配置文件路径（相對路徑錨在 core.paths.DATA_ROOT）
        style_config_file_path: 样式配置文件路径（同上）
        save_paths: 保存路径配置；`image_dir` 給相對路徑時，寫回存檔的 full_image
            仍按原樣保留相對形式（資料格式不變），實際 I/O 才解析成絕對路徑
        force_regen: 是否强制重新生成已存在的文件
        on_warning: 可選訊息回呼 `on_warning(level, message)`，level 為
            "success"／"info"／"warning"／"error"。原本直接寫 UI 的提示全部改由它送出；
            沒給回呼時 warning／error 一律另外印 stderr，不讓失敗無聲。回呼自己的例外
            會被吞掉並印 stderr，不影響出圖。

    Returns:
        (text_files, fullbg_files)：產物路徑清單（絕對路徑）。失敗時回 ([], [])，
        錯誤訊息走 on_warning(level="error")。
    """
    from PIL import Image

    # 進入點先把兩份設定檔正規化成絕對路徑：舊版靠呼叫端 chdir 到資料根才找得到，
    # core 版不准依賴 cwd，相對路徑一律錨在 DATA_ROOT。
    video_config_file = resolve_data_path(video_config_file)
    style_config_file_path = resolve_data_path(style_config_file_path)
    
    def rgb_to_hex(rgb):
        return '#{:02x}{:02x}{:02x}'.format(*[max(0, min(255, x)) for x in rgb])
    
    def get_render_params(style, layout):
        """提取渲染参数"""
        return {
            'font_path': os.path.join(font_path, style['font']),
            'font_size': style['size'],
            'color': rgb_to_hex(style['color']),
            'stroke_color': rgb_to_hex(style['stroke']['color']) if style['stroke']['enable'] else None,
            'stroke_width': style['stroke']['width'],
            'width': layout['width'],
            'padding': tuple(layout['padding']),
            'line_spacing': layout['lineSpacing'],
            'horizontal_align': layout['AlignConfig']['horizontal'],
            'vertical_align': layout['AlignConfig']['vertical'],
            'auto_height': layout['autoHeight'],
        }
    
    def render_signature(seg_type, text, params, position, bg_path, overlay_images=None, oped_template=None):
        """这一张图的内容指纹：文本、渲染参数、位置、底图、模板与前景贴图都要参与。"""
        from core.oped_templates import template_render_signature

        ov_sig = []
        for ov in (overlay_images or []):
            ov_p = str(ov.get("path") or "")
            ov_sig.append({
                "path": os.path.abspath(ov_p) if ov_p else "",
                "stamp": _file_stamp(ov_p) if ov_p else "none",
                "x": round(float(ov.get("x", 0.5)), 4),
                "y": round(float(ov.get("y", 0.5)), 4),
                "scale": round(float(ov.get("scale", 0.25)), 4),
                "opacity": round(float(ov.get("opacity", 1.0)), 3),
            })
        payload = {
            "v": IMAGE_RENDER_MANIFEST_VERSION,
            "type": seg_type,
            "text": text,
            "params": params,
            "position": list(position),
            "bg": os.path.abspath(bg_path) if bg_path else "",
            "bg_stamp": _file_stamp(bg_path) if bg_path else "none",
            "overlays": ov_sig,
            "oped_template_sig": template_render_signature(oped_template),
        }
        return hashlib.sha1(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()

    def merge_text_with_background(
        text_path, bg_path, output_path, position_ratio, overlay_images=None, template_img=None
    ):
        """合并单张文字图、模板层、背景图与前景贴图（贴图位于前景）。"""
        with Image.open(bg_path, 'r') as background_file:
            background = background_file.convert("RGBA")

        if template_img is not None:
            tpl_rgba = template_img.convert("RGBA")
            if tpl_rgba.size != background.size:
                tpl_rgba = tpl_rgba.resize(background.size, Image.Resampling.LANCZOS)
            background.alpha_composite(tpl_rgba)

        if text_path and os.path.exists(text_path):
            with Image.open(text_path, 'r') as text_file:
                text_img = text_file.convert("RGBA")

            text_width, text_height = text_img.size
            bg_width, bg_height = background.size
            if text_width > bg_width or text_height > bg_height:
                raise ValueError(
                    f"文字图 {text_width}×{text_height} 超过背景板 {bg_width}×{bg_height}"
                    f"（{os.path.basename(text_path)}）——请缩短文字或调小字号"
                )

            x = int(bg_width * position_ratio[0])
            y = int(bg_height * position_ratio[1])
            x = max(0, min(x, bg_width - text_width))
            y = max(0, min(y, bg_height - text_height))

            background.paste(text_img, (x, y), text_img)

        if overlay_images:
            composite_overlay_images(background, overlay_images)

        _save_png_atomic(background, output_path)
        return output_path
    
    def update_config_with_image_paths():
        """更新配置文件中的 full_image 路径"""
        try:
            # 重新加载配置（确保获取最新数据）
            config_to_update = load_config(video_config_file)
            style_cfg = load_config(style_config_file_path)
            
            if not config_to_update or not style_cfg:
                raise RuntimeError("无法更新配置：配置文件加载失败")
            
            theme = style_cfg['themes']
            # custom_ 前缀（自定义模式）回退到原模板目录
            intro_theme = theme[7:] if theme.startswith("custom_") else theme
            # image_dir 可能是相對路徑（存檔格式就是相對）：寫回 config 的 full_image
            # 要保留這個相對形式，但檔案檢查一律走解析後的絕對路徑，不再依賴 cwd。
            image_root = save_paths['image_dir']
            intro_bg_path = f"{image_root_path}/Base/intro/{intro_theme}/IntroBase.png".replace("./", "").replace("/", "\\")
            fullbg_dir = os.path.join(image_root, 'fullbg')
            
            # 统计
            total = 0
            filled = 0
            
            # 处理 intro 和 ending
            from core.oped_templates import normalize_oped_template

            for seg_type in ['intro', 'ending']:
                for seg in config_to_update.get(seg_type, []):
                    total += 1
                    file_name = f"{seg['id']}.png"
                    bg_page = seg.get('bg_page', False)
                    no_overlay = seg.get('no_overlay', False)
                    has_tpl = bool(normalize_oped_template(seg.get('oped_template')))
                    tsegs = seg.get('text_segments')

                    if isinstance(tsegs, list) and len(tsegs) >= 2:
                        base_id = seg['id']
                        any_filled = False
                        for j, tseg in enumerate(tsegs):
                            sub_raw = tseg.get('text') or ''
                            sub_clean, _ = parse_oped_text_markers(sub_raw)
                            sub_has_text = bool(sub_clean.strip()) or bool(seg.get('overlay_images')) or has_tpl
                            sub_name = f"{base_id}__seg{j}.png"
                            if no_overlay:
                                sub_full = ""
                            elif bg_page and not sub_has_text:
                                sub_full = intro_bg_path if is_artifact_valid(intro_bg_path) else ""
                            elif not sub_has_text:
                                sub_full = ""
                            else:
                                cand = os.path.join(fullbg_dir, sub_name)
                                sub_full = cand if is_artifact_valid(resolve_data_path(cand)) else ""
                            tseg['full_image'] = sub_full
                            if sub_full:
                                any_filled = True
                        seg['full_image'] = tsegs[0].get('full_image') or ""
                        if any_filled:
                            filled += 1
                        continue

                    raw_text = seg.get('text') or ''
                    clean_text, _ = parse_oped_text_markers(raw_text)
                    has_text = bool(clean_text.strip()) or bool(seg.get('overlay_images')) or has_tpl

                    if no_overlay:
                        # [无底图] 标记：不叠加任何底图（不再依赖 bg_page 前置）
                        full_image_path = ""
                    elif bg_page:
                        # 旧存档兼容：背景板页使用静态模板底图，与文本是否为空无关
                        full_image_path = intro_bg_path if is_artifact_valid(intro_bg_path) else ""
                        if full_image_path:
                            filled += 1
                    elif not has_text:
                        # 普通文本页但文本为空：不能把上一次留下的 fullbg
                        # 当成这次的结果写回去
                        full_image_path = ""
                    else:
                        # 普通文本页面：底图只有真实生成过才写入路径——
                        # 文本为空/生成失败时留下幽灵路径，会让两条渲染路径
                        # 行为分歧（quad 优雅跳过、SegmentUtils 直接炸）
                        candidate = os.path.join(fullbg_dir, file_name)
                        full_image_path = candidate if is_artifact_valid(resolve_data_path(candidate)) else ""
                        if full_image_path:
                            filled += 1
                    
                    seg['full_image'] = full_image_path
            
            # 处理 main
            for seg in config_to_update.get('main', []):
                total += 1
                tsegs = seg.get('text_segments')
                if isinstance(tsegs, list) and len(tsegs) >= 2:
                    base_id = seg['clip_id']
                    any_filled = False
                    for j, tseg in enumerate(tsegs):
                        sub_has_text = bool((tseg.get('text') or '').strip()) or bool(seg.get('overlay_images'))
                        sub_cand = os.path.join(fullbg_dir, f"{base_id}__seg{j}.png")
                        tseg['full_image'] = sub_cand if sub_has_text and is_artifact_valid(resolve_data_path(sub_cand)) else ""
                        if tseg['full_image']:
                            any_filled = True
                    seg['full_image'] = tsegs[0].get('full_image') or ""
                    if any_filled:
                        filled += 1
                    continue

                file_name = f"{seg['clip_id']}.png"
                has_text = bool((seg.get('text') or '').strip()) or bool(seg.get('overlay_images'))
                candidate = os.path.join(fullbg_dir, file_name)
                seg['full_image'] = candidate if has_text and is_artifact_valid(resolve_data_path(candidate)) else ""
                if seg['full_image']:
                    filled += 1
            
            # 保存配置
            save_config(video_config_file, config_to_update)
            _notify(on_warning, "success",
                    f"已更新 {filled}/{total} 个图像路径到配置文件")
            
        except Exception as e:
            # 以前这里只 warning：图片生成了但路径没写回去，页 6 仍会拿旧配置出片。
            # 上抛给外层统一进 render_error，页 6 会据此阻止提交。
            raise RuntimeError(f"更新配置失败：{str(e)}") from e
    
    try:
        # 加载配置
        style_data = load_config(style_config_file_path)
        video_data = load_config(video_config_file)
        
        if not style_data or not video_data:
            # 不能只 st.error 后正常返回：调用方会当成"没有文字要渲染"继续提交视频。
            raise RuntimeError("配置文件加载失败")
        
        styles = style_data['styleConfig']
        layouts = style_data['layoutConfig']
        theme = style_data['themes']
        video_position = style_data['position']['video']
        intro_position = video_position['intro']
        content_position = video_position['content']
        
        # 创建目录（image_dir 可能是相对路径：I/O 前先锚到 DATA_ROOT，不靠 cwd）
        image_root = resolve_data_path(save_paths['image_dir'])
        text_dir = os.path.join(image_root, 'text')
        fullbg_dir = os.path.join(image_root, 'fullbg')
        os.makedirs(text_dir, exist_ok=True)
        os.makedirs(fullbg_dir, exist_ok=True)

        # 上次成功渲染的指纹。旧存档没有这个文件：第一次会全量重画一遍，
        # 之后就只重画文本/样式/位置/底图真正变过的那些。
        manifest_path = os.path.join(image_root, IMAGE_RENDER_MANIFEST_NAME)
        manifest = {}
        if os.path.exists(manifest_path):
            try:
                loaded_manifest = load_config(manifest_path)
                if isinstance(loaded_manifest, dict):
                    manifest = loaded_manifest
            except Exception:
                manifest = {}
        manifest_dirty = False

        # 准备背景路径
        # custom_ 前缀（自定义模式）回退到原模板目录
        intro_theme = theme[7:] if theme.startswith("custom_") else theme
        intro_bg_path = f"{image_root_path}/Base/intro/{intro_theme}/IntroBase.png"
        content_bg_dir = f"{image_root}/background"
        
        # 渲染配置
        render_configs = [
            (video_data.get('intro', []), 'intro', get_render_params(styles['intro'], layouts['intro'])),
            (video_data.get('ending', []), 'ending', get_render_params(styles['intro'], layouts['intro'])),
            (video_data.get('main', []), 'main', get_render_params(styles['content'], layouts['content']))
        ]
        
        text_files = []
        fullbg_files = []
        skipped_count = 0
        
        def _render_one_image_item(seg_type, seg, out_file_name, raw_text, params, position_ratio, bg_path, overlay_images):
            nonlocal skipped_count, manifest_dirty
            from core.oped_templates import normalize_oped_template, render_oped_template

            text = raw_text or ''
            oped_tpl = None
            if seg_type in ('intro', 'ending'):
                text, _ = parse_oped_text_markers(text)
                if seg.get('no_overlay'):
                    return
                oped_tpl = normalize_oped_template(seg.get('oped_template'))
            if (not text or not text.strip()) and not overlay_images and not oped_tpl:
                return

            text_path = os.path.join(text_dir, out_file_name)
            fullbg_path = os.path.join(fullbg_dir, out_file_name)
            key = f"{seg_type}:{out_file_name}"

            seg_params = resolve_text_style_params(params, seg.get('text_style'), font_path)
            clean_text = "" if oped_tpl else (text or '').strip()
            signature = render_signature(
                seg_type, clean_text, seg_params, position_ratio, bg_path,
                overlay_images=overlay_images, oped_template=oped_tpl,
            )

            text_ready = (not clean_text) or is_artifact_valid(text_path)
            if (not force_regen
                    and manifest.get(key) == signature
                    and text_ready
                    and is_artifact_valid(fullbg_path)):
                skipped_count += 1
                if clean_text:
                    text_files.append(text_path)
                fullbg_files.append(fullbg_path)
                return

            saved_text_path = None
            if clean_text:
                rendered = render_text_to_image(
                    text=clean_text,
                    output_path=text_path,
                    **seg_params
                )
                saved_text_path = rendered[1] if isinstance(rendered, tuple) else text_path
                text_files.append(saved_text_path)

            tpl_img = render_oped_template(oped_tpl, style_data) if oped_tpl else None

            if is_artifact_valid(bg_path):
                merge_text_with_background(
                    saved_text_path,
                    bg_path,
                    fullbg_path,
                    position_ratio,
                    overlay_images=overlay_images,
                    template_img=tpl_img,
                )
                fullbg_files.append(fullbg_path)
                manifest[key] = signature
                manifest_dirty = True
            else:
                if os.path.exists(fullbg_path):
                    os.remove(fullbg_path)
                manifest.pop(key, None)
                manifest_dirty = True
                label = "背景图" if seg_type == 'main' else "Intro 背景图"
                _notify(on_warning, "warning", f"{label}不存在，跳过合并: {out_file_name}")

        # 遍历渲染
        for segments, seg_type, params in render_configs:
            for seg in segments:
                overlay_images = [
                    ov for ov in (seg.get('overlay_images') or [])
                    if ov.get('path') and is_artifact_valid(ov.get('path'))
                ]
                base_id = seg['clip_id'] if seg_type == 'main' else seg['id']
                if seg_type == 'main':
                    # main_image 存的是 DATA_ROOT 相對路徑；解析後才開檔，簽名也用它
                    cand_main_bg = resolve_data_path((seg.get('main_image') or '').strip())
                    bg_path = cand_main_bg if is_artifact_valid(cand_main_bg) else os.path.join(content_bg_dir, f"{base_id}.png")
                    position_ratio = content_position
                else:
                    bg_path = intro_bg_path
                    position_ratio = intro_position

                tsegs = seg.get('text_segments')
                if isinstance(tsegs, list) and len(tsegs) >= 2:
                    for j, tseg in enumerate(tsegs):
                        _render_one_image_item(
                            seg_type,
                            seg,
                            f"{base_id}__seg{j}.png",
                            tseg.get('text', ''),
                            params,
                            position_ratio,
                            bg_path,
                            overlay_images,
                        )
                else:
                    _render_one_image_item(
                        seg_type,
                        seg,
                        f"{base_id}.png",
                        seg.get('text', ''),
                        params,
                        position_ratio,
                        bg_path,
                        overlay_images,
                    )
        
        # 显示结果：文字图与整图要分别计数，背景缺失时不能报成"各 N 张"
        new_text_count = len(text_files) - skipped_count
        new_full_count = len(fullbg_files) - skipped_count
        if new_text_count > 0 or new_full_count > 0:
            _notify(on_warning, "success",
                    f"本次生成 {new_text_count} 张文字图 + {new_full_count} 张完整背景图")
        missing_full = max(0, new_text_count - new_full_count)
        if missing_full > 0:
            _notify(on_warning, "warning",
                    f"有 {missing_full} 张文字图没有生成完整背景图"
                    "（背景素材缺失，详见上方警告）")
        if skipped_count > 0:
            _notify(on_warning, "info", f"跳过未变化的 {skipped_count} 组图片")

        failed_emojis = get_failed_emojis()
        if failed_emojis:
            sample = " ".join(sorted(failed_emojis)[:10])
            _notify(on_warning, "warning",
                    f"{len(failed_emojis)} 个 emoji 因网络问题未能下载，相关位置会留空：{sample}")

        if manifest_dirty:
            try:
                save_config(manifest_path, manifest)
            except Exception as e:
                # 指纹写不进去只会导致下次重画，不该拦住本次已经正确的图片
                _notify(on_warning, "warning", f"渲染指纹写入失败（下次会重新生成）：{e}")

        # ========== 关键：更新配置文件中的图像路径 ==========
        update_config_with_image_paths()
        
        return text_files, fullbg_files
        
    except Exception as e:
        # 只 st.error 会被调用方的 st.rerun() 冲掉（页 5 生成完立刻 rerun），用户以为成功。
        # 同时记进 render_error：页 5 与页 6 顶部都有各自的持久展示位。
        # core 版：同一段訊息用 level="error" 交給 on_warning，由 UI 層決定存去哪裡。
        _notify(on_warning, "error", f"生成评论图失败：{e}\n\n{traceback.format_exc()}")
        _notify(on_warning, "error", f"生成失败：{str(e)}")
        _notify(on_warning, "error", traceback.format_exc())
        return [], []
