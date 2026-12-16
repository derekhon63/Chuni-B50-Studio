"""i18n 雙語詞檔與 UI 偏好持久化的契約測試。"""
from __future__ import annotations

import os
import re
import unittest
import uuid

from core import settings_ops
from ui_nicegui import i18n
from ui_nicegui.locales import zh_cn, zh_tw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_ROOT = os.path.join(ROOT, "_tmp")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# 高辨識度跨區詞回歸清單；專有名詞（CHUNITHM、B50、OAuth、FFmpeg 等）不列入。
ZH_CN_FORBIDDEN_TW = (
    "影片", "檔案", "預設", "介面", "滑鼠", "快取", "字型", "音訊",
    "匯出", "匯入", "登入", "專案", "視窗", "剪貼簿", "連結", "重新整理",
    "資料夾", "設定", "支援", "解析度", "清單", "資訊", "儲存", "登出",
    "欄位", "模版", "拖曳", "拖拉", "坐標", "過渡", "寫檔", "落檔",
    "缺檔", "缺档", "写档", "落档", "栏位", "存檔",
)
ZH_TW_FORBIDDEN_CN = (
    "视频", "文件", "默认", "界面", "鼠标", "缓存", "字体", "音频",
    "导出", "导入", "登录", "项目", "窗口", "剪贴板", "链接", "刷新",
    "文件夹", "设置", "支持", "分辨率", "列表", "信息", "保存",
    "服务器", "当前", "本地", "添加", "文本", "配置", "模版",
    "拖动", "坐標", "彈窗", "連網", "條數", "寫檔", "落檔", "幀",
    "字體", "字號", "選中",
)


class MessageCatalogTest(unittest.TestCase):
    def test_key_sets_are_identical(self):
        cn_keys = set(zh_cn.MESSAGES)
        tw_keys = set(zh_tw.MESSAGES)
        self.assertEqual(cn_keys - tw_keys, set(), "繁體詞檔缺少鍵")
        self.assertEqual(tw_keys - cn_keys, set(), "簡體詞檔缺少鍵")

    def test_format_placeholders_are_symmetric(self):
        mismatched = []
        for key in sorted(set(zh_cn.MESSAGES) & set(zh_tw.MESSAGES)):
            cn = set(PLACEHOLDER.findall(zh_cn.MESSAGES[key]))
            tw = set(PLACEHOLDER.findall(zh_tw.MESSAGES[key]))
            if cn != tw:
                mismatched.append(f"{key}: {sorted(cn)} != {sorted(tw)}")
        self.assertEqual(mismatched, [], "同一個鍵的 {var} 佔位符必須對稱")

    def test_every_message_is_non_empty(self):
        empty = [key for key, value in zh_cn.MESSAGES.items() if not str(value).strip()]
        empty += [key for key, value in zh_tw.MESSAGES.items() if not str(value).strip()]
        self.assertEqual(empty, [], "詞檔不允許空字串")

    def test_zh_cn_uses_mainland_terminology(self):
        hits = [
            f"{key}: {term}"
            for key, text in zh_cn.MESSAGES.items()
            for term in ZH_CN_FORBIDDEN_TW
            if term in str(text)
        ]
        self.assertEqual(hits, [], "簡體詞檔混入繁中／台灣慣用語")

    def test_zh_tw_uses_taiwan_terminology(self):
        hits = [
            f"{key}: {term}"
            for key, text in zh_tw.MESSAGES.items()
            for term in ZH_TW_FORBIDDEN_CN
            if term in str(text)
        ]
        self.assertEqual(hits, [], "繁體詞檔混入簡中／大陸慣用語")

    def test_default_language_and_normalization(self):
        self.assertEqual(i18n.DEFAULT_LANG, "zh-CN")
        self.assertEqual(i18n.normalize_lang(None), "zh-CN")
        self.assertEqual(i18n.normalize_lang("zh_CN"), "zh-CN")
        self.assertEqual(i18n.normalize_lang("zh-Hans"), "zh-CN")
        self.assertEqual(i18n.normalize_lang("zh-tw"), "zh-TW")
        self.assertEqual(i18n.normalize_lang("zh-Hant"), "zh-TW")
        self.assertEqual(i18n.normalize_lang("fr"), "zh-CN")

    def test_translation_and_js_subset(self):
        self.assertEqual(i18n.t("shell.stage.save", "zh-CN"), "存档")
        self.assertEqual(i18n.t("shell.stage.save", "zh-TW"), "存檔")
        self.assertEqual(i18n.t("does.not.exist", "zh-TW"), "does.not.exist")
        text = i18n.t("status.saves", "zh-TW", count=3)
        self.assertIn("3", text)
        js = i18n.js_messages("zh-TW")
        self.assertTrue(js)
        self.assertTrue(all(key.startswith("js.") for key in js))

    def test_structured_status_and_capability_helpers(self):
        self.assertEqual(i18n.stage_label("cards_ready", "zh-CN"), "卡片已就绪")
        self.assertEqual(i18n.stage_label("cards_ready", "zh-TW"), "卡片已就緒")
        plan = {
            "detail_items": [
                {"code": "no_source", "params": {"count": 3}},
                {"code": "edit_stale", "params": {}},
            ],
            "details": ["fallback"],
        }
        self.assertEqual(
            i18n.save_details(plan, "zh-CN"),
            ["3 首没有指定视频来源", "剪辑配置比素材旧（要重播/重排）"],
        )
        self.assertEqual(
            i18n.save_details(plan, "zh-TW"),
            ["3 首沒有指定影片來源", "剪輯設定比素材舊（要重播/重排）"],
        )
        info = {
            "problems": [],
            "rows": [
                ["国服[落雪]", "x", "1466", "", "", "ok"],
                ["国服[水鱼]", "x", "1621", "", "", "ok"],
                ["国际服", "x", "1713", "", "", "ok"],
                ["日服", "x", "1787", "", "", "ok"],
            ],
        }
        self.assertEqual(
            i18n.library_brief(info, "zh-CN"),
            "曲库就绪：国服（落雪 1466 · 水鱼 1621）· 国际服 1713 · 日服 1787",
        )
        self.assertEqual(
            i18n.library_brief(info, "zh-TW"),
            "曲庫就緒：國服（落雪 1466 · 水魚 1621）· 國際服 1713 · 日服 1787",
        )
        self.assertEqual(i18n.theme_capability_label("谱面确认框架", "zh-TW"), "譜面確認框架")
        self.assertEqual(i18n.theme_capability_label("谱面确认框架", "zh-CN"), "谱面确认框架")
        self.assertEqual(i18n.theme_capability_label("自定义项", "zh-TW"), "自定义项")
        self.assertEqual(i18n.run_stage_label("download", "zh-CN"), "下载视频")
        self.assertEqual(i18n.run_stage_label("download", "zh-TW"), "下載影片")


class UiPrefsTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(TMP_ROOT, exist_ok=True)
        self.path = os.path.join(
            TMP_ROOT, f"test_i18n_{os.getpid()}_{uuid.uuid4().hex}.yaml")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def _write(self, text: str):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_missing_file_returns_defaults(self):
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-CN", "theme_mode": "auto"})

    def test_round_trip_preserves_comments_and_other_keys(self):
        self._write(
            "# 檔頭註解\n"
            "DOWNLOADER: yt-dlp\n"
            "ui:\n"
            "  language: zh-TW  # 保留這行註解\n"
            "  theme_mode: dark\n"
            "  extra: keep\n"
            "DATA_ROOT: ../chu-gen\n")
        saved = settings_ops.save_ui_prefs(language="zh-CN", config_path=self.path)
        self.assertEqual(saved, {"language": "zh-CN", "theme_mode": "dark"})
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-CN", "theme_mode": "dark"})
        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for expected in ("# 檔頭註解", "# 保留這行註解", "extra: keep",
                         "DOWNLOADER: yt-dlp", "DATA_ROOT: ../chu-gen"):
            self.assertIn(expected, text)

    def test_invalid_values_fall_back(self):
        self._write("ui:\n  language: en-US\n  theme_mode: sepia\n")
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-CN", "theme_mode": "auto"})

    def test_save_invalid_values_normalizes(self):
        saved = settings_ops.save_ui_prefs(language="en-US", theme_mode="sepia",
                                           config_path=self.path)
        self.assertEqual(saved, {"language": "zh-CN", "theme_mode": "auto"})
        self.assertEqual(settings_ops.read_ui_prefs(self.path), saved)

    def test_partial_save_keeps_other_field(self):
        settings_ops.save_ui_prefs(language="zh-TW", theme_mode="light",
                                   config_path=self.path)
        settings_ops.save_ui_prefs(theme_mode="dark", config_path=self.path)
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-TW", "theme_mode": "dark"})

    def test_save_creates_missing_file_with_ui_section(self):
        settings_ops.save_ui_prefs(language="zh-TW", config_path=self.path)
        self.assertTrue(os.path.isfile(self.path))
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-TW", "theme_mode": "auto"})

    def test_broken_yaml_is_not_overwritten(self):
        self._write("ui: [broken\n")
        with self.assertRaises(Exception):
            settings_ops.save_ui_prefs(language="zh-TW", config_path=self.path)
        with open(self.path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "ui: [broken\n")


if __name__ == "__main__":
    unittest.main()
