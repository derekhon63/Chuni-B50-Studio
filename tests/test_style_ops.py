"""樣式編輯 core 層契約測試（`core/style_ops.py`）。

全部零真實存檔、零真實繪圖：存檔用 tempfile 現造，模板結構直接讀
`assets/themes/*.json`（那是隨程式分發的資產，只讀），預覽用 mock 換掉
`generate_single_image`（在臨時目錄造一個假 PNG）。涵蓋：

- `get_style_editor_state`：欄位由**模板實際鍵結構**推導（不是抄死的鍵清單）、
  根 `size` 與 `styleConfig.*.size` 分屬兩個 group、`position.video` 不出現、
  px／0～1 比例／浮點 px 的判定、RGB 採三元組單鍵、對齊 options、缺檔時的降級形狀、
  壞檔時仍拋 `CoreError`。
- `update_style_params`：嚴格白名單（未知鍵、`position.video`）、空 patch、
  RGB 越界、size／maxWidth 非正整數、對齊枚舉外、比例越界、
  寫入後 `get_style_editor_state` 讀得回、沒被 patch 的深層鍵完整保留、
  列表只改一格不截斷、`.bak` 備份、`custom_` 前綴。
- `enable_custom_style`：解鎖後 `is_custom=True` 且 `themes` 有 `custom_` 前綴、
  已是自訂時不重寫檔案、模板檔不存在時回 `ok=False` 而不是丟錯。
- `clear_custom_style`：刪檔（`.bak` 保留）、重複清除不算錯、`DATA_ROOT` 外的路徑被擋。
- 相對路徑：`paths.data_root()` 與 cwd 不同時，相對 `save_paths` 仍錨在資料根
  （state／preview／clear 都不讀寫 cwd）；含 `..` 越界與等於資料根一律
  `path_outside_data_root`；preview 不讀 cwd 的同名誘餌檔。
- `render_style_preview_png`：回 PNG bytes、臨時目錄已清、不落檔到存檔目錄、
  缺成績資料是 `NotReady`、缺樣式檔是 `customization_missing`、
  沒有產物／渲染失敗一律 `preview_failed`。
- 架構守門：AST 掃 `core/style_ops.py` 不得 import
  `nicegui`／`streamlit`／`yt_dlp`／`subprocess`。
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from core import paths, style_ops
from core.contracts import CoreError, NotReady

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN = {"nicegui", "streamlit", "yt_dlp", "subprocess"}
REQUIRED_FIELD_KEYS = {"key", "label", "group", "kind", "value", "min", "max",
                       "step", "unit", "options", "note"}

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake-preview-bytes" + b"\x00" * 8


# --------------------------------------------------------------------- 工具


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)


def _read_json(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_raw(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _file_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def _theme_json(name: str) -> dict:
    """真模板（`assets/themes/<name>.json`）複製一份；測試只讀，不改這些資產。"""
    source = os.path.join(paths.resolve_app_path(os.path.join("assets", "themes")),
                          f"{name}.json")
    with open(source, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _fields(state) -> dict:
    return {field["key"]: field for field in state["fields"]}


class _SaveFixture(unittest.TestCase):
    """每個測試一份臨時存檔（`b30_datas/player/<ts>/…`），零真實 `_data`。"""

    theme = "default"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp)
        self.save_dir = os.path.dirname(self.paths["custom_style"])
        self.style_path = self.paths["custom_style"]
        self.bak_path = self.style_path + ".bak"
        _write_json(self.style_path, _theme_json(self.theme))
        # clear_custom_style 會驗 DATA_ROOT：把資料根指到本次臨時目錄，測試不碰真實資料根
        patcher = mock.patch.object(paths, "DATA_ROOT", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def relative_paths(self) -> dict:
        """把存檔路徑轉成相對 tmp 的形狀，模擬存檔內的相對路徑語義。"""
        return {key: (os.path.relpath(value, self.tmp) if isinstance(value, str) else value)
                for key, value in self.paths.items()}

    def enter_decoy_cwd(self) -> str:
        """切到臨時誘餌 cwd；測試真的寫到 cwd 時只會髒這裡，不會髒 repo。"""
        decoy = tempfile.mkdtemp(prefix="chugen_cwd_decoy_")
        self.addCleanup(shutil.rmtree, decoy, ignore_errors=True)
        previous = os.getcwd()
        os.chdir(decoy)
        self.addCleanup(os.chdir, previous)
        return decoy

    @staticmethod
    def tree(root: str) -> list:
        """目錄底下所有檔案的相對路徑（用來檢查 cwd 有沒有被偷寫）。"""
        found = []
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                found.append(os.path.relpath(os.path.join(dirpath, name), root))
        return sorted(found)


class DataRootPathTest(_SaveFixture):
    """資料根必須是解析出來的值，不能是行程的 cwd。"""

    def test_chugen_data_root_env_is_not_the_cwd(self):
        with mock.patch.dict(os.environ, {"CHUGEN_DATA_ROOT": self.tmp}):
            with mock.patch.object(paths, "DATA_ROOT", self.tmp):
                root = os.path.normcase(os.path.abspath(paths.data_root()))
                cwd = os.path.normcase(os.path.abspath(os.getcwd()))
        self.assertEqual(root, os.path.normcase(os.path.abspath(self.tmp)))
        self.assertNotEqual(root, cwd, "資料根不可以等於行程 cwd，否則相對路徑會讀錯")


# --------------------------------------------------------------------- 欄位推導


class StyleEditorStateTest(_SaveFixture):
    def test_fields_come_from_the_template_structure(self):
        state = style_ops.get_style_editor_state(self.paths)
        self.assertTrue(state["exists"])
        self.assertFalse(state["is_custom"])
        self.assertEqual(state["theme_name"], "default")
        fields = _fields(state)
        # default 模板真的有的鍵（由結構推導，不是硬編的清單）
        for key in ("position.image.score.0", "position.image.score.1",
                    "position.image.level.integer.0", "position.image.playCount.base.1",
                    "size.level", "styleConfig.content.size", "maxWidth.title",
                    "align.title", "layoutConfig.content.AlignConfig.vertical"):
            self.assertIn(key, fields, key)
        # 唯讀的影片區塊不出現
        self.assertEqual([key for key in fields if "video" in key], [])

    def test_every_field_is_json_serialisable_and_complete(self):
        state = style_ops.get_style_editor_state(self.paths)
        for field in state["fields"]:
            self.assertEqual(REQUIRED_FIELD_KEYS - set(field), set(), field["key"])
            self.assertIn(field["group"], style_ops.GROUP_LABELS)
            self.assertIn(field["kind"], {"int", "ratio", "rgb", "enum", "text"})
        json.dumps(state)  # 不丟 TypeError 才算「JSON 可序列化」

    def test_root_size_and_text_size_are_separate_groups(self):
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        root = fields["size.level"]
        text = fields["styleConfig.content.size"]
        self.assertEqual(root["group"], "size_root")
        self.assertEqual(root["unit"], "px")
        self.assertIn("根 size", root["note"])
        self.assertEqual(text["group"], "size_style")
        self.assertIn("styleConfig.content.size", text["note"])
        # 兩個不同來源，值也各自是各自的
        self.assertEqual(root["value"], 45)
        self.assertEqual(text["value"], 32)

    def test_rgb_is_one_field_with_a_triplet(self):
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        color = fields["styleConfig.content.color"]
        self.assertEqual(color["kind"], "rgb")
        self.assertEqual(color["value"], [120, 65, 14])
        self.assertEqual((color["min"], color["max"]), (0, 255))
        self.assertNotIn("styleConfig.content.color.0", fields)
        # 巢狀色票（color.level.integer）也只給一個三元組鍵
        self.assertEqual(fields["color.level.integer"]["value"], [255, 255, 255])

    def test_align_options_follow_the_axis(self):
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        self.assertEqual(fields["align.title"]["options"], list(style_ops.H_ALIGNS))
        self.assertEqual(fields["layoutConfig.content.AlignConfig.vertical"]["options"],
                         list(style_ops.V_ALIGNS))
        self.assertEqual(fields["layoutConfig.content.AlignConfig.horizontal"]["options"],
                         list(style_ops.H_ALIGNS))

    def test_stroke_fields_are_bool_switch_width_and_colour(self):
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        switch = fields["styleConfig.content.stroke.enable"]
        self.assertEqual(switch["kind"], "enum")
        self.assertEqual(switch["options"], [True, False])
        self.assertIs(switch["value"], False)
        width = fields["styleConfig.content.stroke.width"]
        self.assertEqual(width["group"], "stroke")
        self.assertEqual((width["min"], width["max"]), (0, 12))
        self.assertEqual(fields["styleConfig.content.stroke.color"]["kind"], "rgb")

    def test_font_is_a_text_field(self):
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        font = fields["styleConfig.intro.font"]
        self.assertEqual(font["kind"], "text")
        self.assertEqual(font["group"], "size_style")
        self.assertIn("font", font["note"])

    def test_integer_pixels_and_float_pixels_and_ratio(self):
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        # default：整數座標 → px、步進 1、不可有小數
        score_x = fields["position.image.score.0"]
        self.assertEqual((score_x["kind"], score_x["unit"], score_x["step"]), ("int", "px", 1))
        self.assertFalse(score_x["allow_decimal"])
        # mmj 的 1650.9：浮點但 >1 → 仍算 px，允許小數
        _write_json(self.style_path, _theme_json("mmj"))
        mmj = _fields(style_ops.get_style_editor_state(self.paths))
        self.assertEqual(mmj["position.image.score.0"]["kind"], "int")
        self.assertEqual(mmj["position.image.score.0"]["unit"], "px")
        self.assertTrue(mmj["position.image.score.0"]["allow_decimal"])
        self.assertAlmostEqual(mmj["position.image.score.0"]["value"], 1650.9)
        # 0～1 的浮點 → ratio；模板檔不存在就退回「只看目前存檔結構」
        data = _theme_json("default")
        data["themes"] = "custom_not_a_shipped_theme"
        data["position"]["image"]["score"] = [0.5, 0.25]
        _write_json(self.style_path, data)
        ratio = _fields(style_ops.get_style_editor_state(self.paths))
        field = ratio["position.image.score.0"]
        self.assertEqual((field["kind"], field["unit"], field["step"]), ("ratio", "ratio", 0.1))
        self.assertEqual((field["min"], field["max"]), (0.0, 1.0))
        self.assertEqual(field["value"], 0.5)

    def test_missing_customization_is_not_an_error(self):
        os.remove(self.style_path)
        state = style_ops.get_style_editor_state(self.paths)
        self.assertEqual(state, {"exists": False, "is_custom": False, "theme_name": "",
                                 "customization": {}, "fields": []})

    def test_custom_prefix_is_stripped_from_theme_name(self):
        data = _theme_json("mmj")
        data["themes"] = "custom_mmj"
        _write_json(self.style_path, data)
        state = style_ops.get_style_editor_state(self.paths)
        self.assertTrue(state["is_custom"])
        self.assertEqual(state["theme_name"], "mmj")

    def test_broken_customization_still_raises(self):
        _write_raw(self.style_path, "{not json")
        with self.assertRaises(CoreError) as ctx:
            style_ops.get_style_editor_state(self.paths)
        self.assertEqual(ctx.exception.code, "customization_unreadable")

    def test_missing_save_paths_key_raises(self):
        with self.assertRaises(CoreError) as ctx:
            style_ops.get_style_editor_state({})
        self.assertEqual(ctx.exception.code, "save_paths_invalid")

    def test_relative_save_paths_anchor_to_data_root(self):
        state = style_ops.get_style_editor_state(self.relative_paths())
        self.assertTrue(state["exists"], "相對路徑要能讀到資料根下的樣式檔")
        self.assertEqual(state["theme_name"], "default")
        self.assertIn("position.image.score.0", _fields(state))


# --------------------------------------------------------------------- 寫參數


class UpdateStyleParamsTest(_SaveFixture):
    def test_unknown_keys_are_rejected_with_the_available_keys(self):
        for patch in ({"position.video.height": 1},
                      {"not.a.real.key": 1},
                      {"size.level": 45, "position.image.score.0": 10, "nope": 1}):
            with self.subTest(patch=patch):
                with self.assertRaises(CoreError) as ctx:
                    style_ops.update_style_params(self.paths, patch)
                self.assertEqual(ctx.exception.code, "style_key_invalid")
                self.assertIn("不認識的樣式鍵", ctx.exception.message)
                self.assertIn("可用的鍵", ctx.exception.message)

    def test_non_mapping_patch_is_rejected(self):
        for bad in ([("size.level", 1)], "size.level=1", None, 42):
            with self.subTest(patch=bad):
                with self.assertRaises(CoreError) as ctx:
                    style_ops.update_style_params(self.paths, bad)
                self.assertEqual(ctx.exception.code, "style_key_invalid")

    def test_empty_patch_is_no_change(self):
        with self.assertRaises(CoreError) as ctx:
            style_ops.update_style_params(self.paths, {})
        self.assertEqual(ctx.exception.code, "no_change")

    def test_rgb_out_of_range_is_rejected(self):
        for value in ([256, 0, 0], [-1, 0, 0], [0, 0, 300], [1, 2], "255,255,255",
                      [0, 0, True], [0.0, 0, 0]):
            with self.subTest(value=value):
                with self.assertRaises(CoreError) as ctx:
                    style_ops.update_style_params(
                        self.paths, {"styleConfig.content.color": value})
                self.assertEqual(ctx.exception.code, "style_value_invalid")

    def test_size_and_maxwidth_need_positive_integers(self):
        for key in ("size.level", "maxWidth.title"):
            for value in (0, -5, 1.5, "45", True):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(CoreError) as ctx:
                        style_ops.update_style_params(self.paths, {key: value})
                    self.assertEqual(ctx.exception.code, "style_value_invalid")
            # 上界也要擋（4000 以上只會是打字錯誤）
            with self.assertRaises(CoreError):
                style_ops.update_style_params(self.paths, {key: 4001})

    def test_align_outside_the_enum_is_rejected(self):
        for value in ("middle", "LEFT", "", None, 1, True):
            with self.subTest(value=value):
                with self.assertRaises(CoreError) as ctx:
                    style_ops.update_style_params(self.paths, {"align.title": value})
                self.assertEqual(ctx.exception.code, "style_value_invalid")
        with self.assertRaises(CoreError):
            style_ops.update_style_params(
                self.paths, {"layoutConfig.content.AlignConfig.vertical": "left"})

    def test_stroke_width_is_bounded_and_text_must_not_be_empty(self):
        with self.assertRaises(CoreError):
            style_ops.update_style_params(self.paths, {"styleConfig.content.stroke.width": 13})
        with self.assertRaises(CoreError):
            style_ops.update_style_params(self.paths, {"styleConfig.content.font": "   "})

    def test_ratio_values_are_bounded(self):
        data = _theme_json("default")
        data["themes"] = "custom_not_a_shipped_theme"
        data["position"]["image"]["score"] = [0.5, 0.25]
        _write_json(self.style_path, data)
        result = style_ops.update_style_params(self.paths, {"position.image.score.0": 0.75})
        self.assertEqual(result["customization"]["position"]["image"]["score"], [0.75, 0.25])
        for value in (1.5, -0.1, "0.5", True):
            with self.subTest(value=value):
                with self.assertRaises(CoreError) as ctx:
                    style_ops.update_style_params(self.paths, {"position.image.score.0": value})
                self.assertEqual(ctx.exception.code, "style_value_invalid")

    def test_patch_writes_and_reads_back_keeping_untouched_keys(self):
        before = style_ops.get_style_editor_state(self.paths)["customization"]
        result = style_ops.update_style_params(self.paths, {
            "position.image.score.0": 500,
            "size.title": 60,
            "styleConfig.content.color": [10, 20, 30],
            "styleConfig.content.stroke.width": 3,
            "align.title": "center",
        })
        self.assertEqual(result["updated_keys"], [
            "align.title", "position.image.score.0", "size.title",
            "styleConfig.content.color", "styleConfig.content.stroke.width"])
        self.assertEqual(result["themes"], "custom_default")

        after = _read_json(self.style_path)
        self.assertEqual(after, result["customization"], "回傳值要等於落盤內容")
        # 改到的鍵
        self.assertEqual(after["position"]["image"]["score"], [500, 958])
        self.assertEqual(after["size"]["title"], 60)
        self.assertEqual(after["styleConfig"]["content"]["color"], [10, 20, 30])
        self.assertEqual(after["styleConfig"]["content"]["stroke"]["width"], 3)
        self.assertEqual(after["align"]["title"], "center")
        # 沒被 patch 到的深層鍵一個都不動
        self.assertEqual(after["styleConfig"]["content"]["stroke"]["color"],
                         before["styleConfig"]["content"]["stroke"]["color"])
        self.assertEqual(after["styleConfig"]["intro"],
                         before["styleConfig"]["intro"])
        self.assertEqual(after["position"]["image"]["level"]["integer"], [100, 884])
        self.assertEqual(after["position"]["image"]["playCount"],
                         before["position"]["image"]["playCount"])
        self.assertEqual(after["maxWidth"], before["maxWidth"])
        self.assertEqual(after["layoutConfig"], before["layoutConfig"])
        self.assertTrue(os.path.exists(self.bak_path), "寫入前要先備份成 .bak")
        self.assertEqual(_read_json(self.bak_path)["themes"], before["themes"])

        # 再從 state 讀回來，值一致
        fields = _fields(style_ops.get_style_editor_state(self.paths))
        self.assertEqual(fields["position.image.score.0"]["value"], 500)
        self.assertEqual(fields["size.title"]["value"], 60)
        self.assertEqual(fields["styleConfig.content.color"]["value"], [10, 20, 30])
        self.assertEqual(fields["align.title"]["value"], "center")

    def test_rejected_patch_leaves_the_file_untouched(self):
        before = _file_bytes(self.style_path)
        with self.assertRaises(CoreError):
            style_ops.update_style_params(
                self.paths, {"size.title": 60, "styleConfig.content.color": [999, 0, 0]})
        self.assertEqual(_file_bytes(self.style_path), before)
        self.assertFalse(os.path.exists(self.bak_path), "校驗失敗不該留 .bak")

    def test_patch_without_style_file_raises_missing(self):
        os.remove(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            style_ops.update_style_params(self.paths, {"size.title": 60})
        self.assertEqual(ctx.exception.code, "customization_missing")


# --------------------------------------------------------------------- 解鎖／清除


class EnableCustomStyleTest(_SaveFixture):
    def test_enable_prefixes_the_theme(self):
        result = style_ops.enable_custom_style(self.paths)
        self.assertTrue(result["ok"])
        self.assertEqual(result["theme"], "custom_default")
        self.assertTrue(result["is_custom"])
        self.assertEqual(result["message"], "")
        self.assertEqual(_read_json(self.style_path)["themes"], "custom_default")
        state = style_ops.get_style_editor_state(self.paths)
        self.assertTrue(state["is_custom"])
        self.assertEqual(state["theme_name"], "default")

    def test_enable_is_idempotent_and_does_not_rewrite(self):
        style_ops.enable_custom_style(self.paths)
        before = _file_bytes(self.style_path)
        result = style_ops.enable_custom_style(self.paths)
        self.assertTrue(result["ok"])
        self.assertEqual(result["theme"], "custom_default")
        self.assertEqual(_file_bytes(self.style_path), before,
                         "已是 custom_ 就不該再從模板覆蓋一次")

    def test_enable_without_a_template_file_returns_ok_false(self):
        data = _theme_json("default")
        data["themes"] = "no_such_template"
        _write_json(self.style_path, data)
        result = style_ops.enable_custom_style(self.paths)
        self.assertFalse(result["ok"])
        self.assertTrue(result["message"])
        self.assertEqual(_read_json(self.style_path)["themes"], "no_such_template")

    def test_enable_creates_the_style_file_when_missing(self):
        os.remove(self.style_path)
        result = style_ops.enable_custom_style(self.paths)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["theme"], "custom_default")
        self.assertTrue(style_ops.get_style_editor_state(self.paths)["is_custom"])


class ClearCustomStyleTest(_SaveFixture):
    def test_clear_removes_the_style_file(self):
        shutil.copy2(self.style_path, self.bak_path)
        result = style_ops.clear_custom_style(self.paths)
        self.assertTrue(result["ok"])
        self.assertTrue(result["removed"])
        self.assertEqual(result["path"], os.path.realpath(self.style_path))
        self.assertFalse(os.path.exists(self.style_path))
        self.assertTrue(os.path.exists(self.bak_path), "只刪 customization.json，.bak 要留著")

    def test_clear_twice_is_not_an_error(self):
        style_ops.clear_custom_style(self.paths)
        second = style_ops.clear_custom_style(self.paths)
        self.assertTrue(second["ok"])
        self.assertFalse(second["removed"])

    def test_clear_outside_data_root_is_rejected(self):
        before = _file_bytes(self.style_path)
        with mock.patch.object(paths, "DATA_ROOT", os.path.join(self.tmp, "elsewhere")):
            with self.assertRaises(CoreError) as ctx:
                style_ops.clear_custom_style(self.paths)
        self.assertEqual(ctx.exception.code, "path_outside_data_root")
        self.assertEqual(_file_bytes(self.style_path), before)

    def test_clear_without_save_paths_key_raises(self):
        with self.assertRaises(CoreError) as ctx:
            style_ops.clear_custom_style({})
        self.assertEqual(ctx.exception.code, "save_paths_invalid")

    def test_relative_clear_removes_the_data_root_file(self):
        decoy = self.enter_decoy_cwd()
        relative = self.relative_paths()
        decoy_style = os.path.join(decoy, relative["custom_style"])
        _write_raw(decoy_style, "cwd 的同名誘餌檔")
        before = self.tree(decoy)
        result = style_ops.clear_custom_style(relative)
        self.assertTrue(result["removed"])
        self.assertEqual(result["path"], os.path.realpath(self.style_path))
        self.assertFalse(os.path.exists(self.style_path), "要刪的是資料根下的相對檔")
        self.assertTrue(os.path.exists(decoy_style), "cwd 的同名誘餌不准被當成目標")
        self.assertEqual(self.tree(decoy), before, "clear 不准在 cwd 留下 manifest 或其他檔")

    def test_relative_path_with_parent_escape_is_rejected(self):
        outside_dir = tempfile.mkdtemp(prefix="chugen_outside_")
        self.addCleanup(shutil.rmtree, outside_dir, ignore_errors=True)
        outside_style = os.path.join(outside_dir, "customization.json")
        _write_json(outside_style, _theme_json("default"))
        relative = self.relative_paths()
        relative["custom_style"] = os.path.relpath(outside_style, self.tmp)
        self.assertTrue(relative["custom_style"].startswith(".."),
                        "測試前提：要造出含 .. 的相對路徑")
        with self.assertRaises(CoreError) as ctx:
            style_ops.clear_custom_style(relative)
        self.assertEqual(ctx.exception.code, "path_outside_data_root")
        self.assertTrue(os.path.exists(outside_style), "越界路徑的檔一個都不能刪")

    def test_data_root_itself_is_rejected(self):
        relative = self.relative_paths()
        relative["custom_style"] = "."
        with self.assertRaises(CoreError) as ctx:
            style_ops.clear_custom_style(relative)
        self.assertEqual(ctx.exception.code, "path_outside_data_root")
        self.assertTrue(os.path.exists(self.style_path), "拒絕根目錄時不能誤刪樣式檔")


# --------------------------------------------------------------------- 預覽


class PreviewPngTest(_SaveFixture):
    def setUp(self):
        super().setUp()
        _write_json(self.paths["data_file"], [{
            "clip_id": "Best_1", "id": 1, "song_name": "曲一", "artist": "曲師一",
            "level_index": 3, "score": 1009500, "rating": 15.25,
            "level": 15.2, "level_next": 15.3,
            "full_combo": "fullcombo", "full_chain": "",
            "play_count": 12,
        }])

    def _fake_render(self, seen, *, write_png=True, fail=None):
        def fake(record, style_config, output_path, **kwargs):
            seen["record"] = record
            seen["style"] = style_config
            seen["dir"] = output_path
            seen["kwargs"] = kwargs
            if fail is not None:
                raise fail
            if write_png:
                os.makedirs(output_path, exist_ok=True)
                with open(os.path.join(output_path, "Best_1.png"), "wb") as handle:
                    handle.write(PNG_BYTES)
        return fake

    def _patch_render(self, fake):
        patcher = mock.patch("core.image_utils.generate_single_image", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_returns_png_bytes_and_cleans_the_temp_dir(self):
        seen = {}
        self._patch_render(self._fake_render(seen))
        before = sorted(os.listdir(self.save_dir))
        data = style_ops.render_style_preview_png(self.paths)
        self.assertEqual(data, PNG_BYTES)
        self.assertTrue(seen["dir"])
        self.assertFalse(os.path.exists(seen["dir"]), "臨時目錄要整個刪掉")
        self.assertFalse(os.path.realpath(seen["dir"]).startswith(
            os.path.realpath(self.save_dir)), "預覽不准落在存檔目錄")
        self.assertEqual(sorted(os.listdir(self.save_dir)), before, "存檔目錄不准多出檔案")
        # 傳給渲染器的樣式就是存檔裡那一份，成績是第一筆
        self.assertEqual(seen["style"]["themes"], "default")
        self.assertEqual(seen["record"]["clip_id"], "Best_1")

    def test_relative_paths_anchor_to_data_root_and_ignore_cwd(self):
        decoy = self.enter_decoy_cwd()
        relative = self.relative_paths()
        # cwd 的同名誘餌是空清單：唸到它就會變 NotReady，唸到資料根才有 PNG
        _write_json(os.path.join(decoy, relative["data_file"]), [])
        before = self.tree(decoy)
        seen = {}
        self._patch_render(self._fake_render(seen))
        data = style_ops.render_style_preview_png(relative)
        self.assertEqual(data, PNG_BYTES)
        self.assertEqual(seen["record"]["clip_id"], "Best_1")
        self.assertEqual(seen["style"]["themes"], "default")
        self.assertEqual(self.tree(decoy), before, "預覽不准讀寫 cwd")

    def test_temp_dir_is_cleaned_even_when_rendering_fails(self):
        seen = {}
        self._patch_render(self._fake_render(seen, fail=RuntimeError("底圖不存在")))
        with self.assertRaises(CoreError) as ctx:
            style_ops.render_style_preview_png(self.paths)
        self.assertEqual(ctx.exception.code, "preview_failed")
        self.assertIn("底圖不存在", ctx.exception.message)
        self.assertFalse(os.path.exists(seen["dir"]))

    def test_no_png_is_preview_failed(self):
        seen = {}
        self._patch_render(self._fake_render(seen, write_png=False))
        with self.assertRaises(CoreError) as ctx:
            style_ops.render_style_preview_png(self.paths)
        self.assertEqual(ctx.exception.code, "preview_failed")
        self.assertFalse(os.path.exists(seen["dir"]))

    def test_missing_data_file_is_not_ready(self):
        os.remove(self.paths["data_file"])
        with self.assertRaises(NotReady) as ctx:
            style_ops.render_style_preview_png(self.paths)
        self.assertIn("b30_config.json", ctx.exception.reason)
        self.assertTrue(ctx.exception.hint)

    def test_empty_records_is_not_ready(self):
        _write_json(self.paths["data_file"], [])
        with self.assertRaises(NotReady):
            style_ops.render_style_preview_png(self.paths)

    def test_missing_style_file_raises_customization_missing(self):
        os.remove(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            style_ops.render_style_preview_png(self.paths)
        self.assertEqual(ctx.exception.code, "customization_missing")

    def test_bad_clip_id_is_preview_failed(self):
        _write_json(self.paths["data_file"], [{"clip_id": "nounderscore",
                                               "level_index": 3, "score": 1}])
        with self.assertRaises(CoreError) as ctx:
            style_ops.render_style_preview_png(self.paths)
        self.assertEqual(ctx.exception.code, "preview_failed")

    def test_missing_save_paths_key_raises(self):
        with self.assertRaises(CoreError) as ctx:
            style_ops.render_style_preview_png({})
        self.assertEqual(ctx.exception.code, "save_paths_invalid")


# --------------------------------------------------------------------- 架構守門


class StyleOpsArchitectureTest(unittest.TestCase):
    def test_module_imports_no_forbidden_modules(self):
        path = os.path.join(ROOT, "core", "style_ops.py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                roots.add((node.module or "").split(".")[0])
        self.assertEqual(roots & FORBIDDEN, set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
