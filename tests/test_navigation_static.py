"""導航註冊表的靜態回歸測試（不啟動 Streamlit，秒級）。

為什麼需要：2026-12-08 晚把四個舊頁改成 visibility="hidden" 時踩過一次——頁面物件建了、
卻忘記一併傳進 st.navigation（visibility 只負責不畫在側欄，不負責註冊）。症狀是
st.page_link 在執行期丟 StreamlitPageNotFoundError，而既有 52 條 SaveState 測試完全
看不到這件事（全綠）。這裡用 AST 把「哪些頁被建出來、哪些頁真的被註冊」對起來。

執行：venv\\Scripts\\python.exe -m unittest discover tests -v
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "st_app.py"
SETTINGS = ROOT / "st_pages" / "_settings_panel.py"
SETTINGS_PAGE = ROOT / "st_pages" / "0_homepage.py"
SETUP = ROOT / "st_pages" / "1_Setup_Achivments.py"


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _is_page_call(node) -> bool:
    return (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "Page")


def _keyword(call, name):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _first_string_arg(call):
    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        return call.args[0].value
    return None


class PageRegistryTest(unittest.TestCase):
    """st_app.py：隱藏頁建了就要註冊，且指到的檔案真的存在。"""

    @classmethod
    def setUpClass(cls):
        cls.tree = _tree(APP)
        # 所有 st.Page(...) 賦值：變數名 -> call
        cls.page_vars = {}
        for node in ast.walk(cls.tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if _is_page_call(node.value):
                    cls.page_vars[node.targets[0].id] = node.value
            # if 分支裡的 prepare = st.Page(...)
            elif isinstance(node, ast.If):
                for branch in (node.body, node.orelse):
                    for sub in branch:
                        if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                            if _is_page_call(sub.value):
                                cls.page_vars[sub.targets[0].id] = sub.value
        # 註冊到導航清單的變數名：收集所有 List 裡出現的 Name（涵蓋 _flow_pages 的兩段）
        cls.registered = set()
        for node in ast.walk(cls.tree):
            if isinstance(node, ast.List):
                for elt in node.elts:
                    if isinstance(elt, ast.Name):
                        cls.registered.add(elt.id)

    def test_page_objects_are_created(self):
        self.assertGreaterEqual(len(self.page_vars), 5,
                                f"st.Page 物件數量不對：{sorted(self.page_vars)}")

    def test_flow_has_four_visible_pages(self):
        """流程只留 ① 存檔 ② 準備 ③ 剪輯 ④ 匯出；「設定」改放側欄左下開彈窗，不佔編號。"""
        visible = [name for name, call in self.page_vars.items()
                   if not (isinstance(_keyword(call, "visibility"), ast.Constant)
                           and _keyword(call, "visibility").value == "hidden")]
        self.assertEqual(sorted(visible),
                         ["composite", "edit_comment", "prepare", "setup"],
                         "可見流程頁不是四頁；若刻意增減，請同步更新本測試")

    def test_only_settings_page_is_hidden(self):
        hidden = [name for name, call in self.page_vars.items()
                  if isinstance(_keyword(call, "visibility"), ast.Constant)
                  and _keyword(call, "visibility").value == "hidden"]
        self.assertEqual(sorted(hidden), ["homepage"],
                         "只剩「設定」頁需要隱藏（/homepage 深連結）；其他舊頁不該再註冊成頁面")

    def test_legacy_tools_are_not_pages(self):
        """四個進階工具已內嵌進設定，不可再註冊成獨立頁面。

        唯一例外：2_Prepare.py 不存在時，② 準備 會退回舊的 Generate_Pic_Resources 頁
        （降級分支，正常檢出不會跑到），所以它允許出現一次。
        """
        source = APP.read_text(encoding="utf-8")
        for path in ("st_pages/3_Confirm_Videos.py",
                     "st_pages/Custom_Video_Style.py",
                     "st_pages/Make_Custom_Save.py"):
            self.assertNotIn(f'st.Page("{path}"', source,
                             f"{path} 又被註冊成頁面了；使用者要求內嵌進設定")
        self.assertLessEqual(
            source.count('st.Page("st_pages/Generate_Pic_Resources.py"'), 1,
            "Generate_Pic_Resources 只允許留 ② 準備的降級分支一處註冊")
        self.assertIn('st.Page("st_pages/0_homepage.py"', source,
                      "設定頁（/homepage 深連結）必須保留註冊")

    def test_every_page_is_registered_in_navigation(self):
        missing = sorted(set(self.page_vars) - self.registered)
        self.assertEqual(missing, [],
                         "這些 st.Page 建了卻沒放進 st.navigation 的頁面清單，"
                         f"st.page_link 會找不到（實際踩過）：{missing}")

    def test_hidden_page_files_exist(self):
        rel = _first_string_arg(self.page_vars["homepage"])
        self.assertIsNotNone(rel, "homepage 的路徑不是字面字串")
        self.assertTrue((ROOT / rel).is_file(), f"homepage 指到不存在的檔案：{rel}")


class SettingsEntriesTest(unittest.TestCase):
    """設定面板：以「詳細版的步驟」分組；四個工具內嵌在各自步驟底下（不是獨立頁、也不再另開一組）。"""

    @classmethod
    def setUpClass(cls):
        cls.source = SETTINGS.read_text(encoding="utf-8")

    def test_nav_is_step_based(self):
        for step in ("step:setup", "step:prepare", "step:edit", "step:export"):
            self.assertIn(f'"{step}"', self.source, f"左側導覽少了 {step}")
        for label in ("① 存檔", "② 準備", "③ 模版", "④ 匯出"):
            self.assertIn(label, self.source, f"左側導覽少了步驟「{label}」")

    def test_no_standalone_tool_group(self):
        # 工具不再獨立成「進階工具」一組，而是掛在各步驟下面
        self.assertIn("STEP_TOOLS", self.source, "缺少「步驟 → 工具」對應表")
        self.assertNotIn("def render_tools", self.source)

    def test_embedded_page_paths_present(self):
        for path in ("st_pages/Generate_Pic_Resources.py",
                     "st_pages/3_Confirm_Videos.py",
                     "st_pages/Custom_Video_Style.py",
                     "st_pages/Make_Custom_Save.py"):
            self.assertIn(path, self.source, f"設定面板少了這個內嵌工具：{path}")

    def test_tools_are_embedded_not_linked(self):
        self.assertIn("def _render_embedded_page", self.source, "缺少內嵌渲染器")
        self.assertIn("exec(code", self.source, "內嵌渲染器沒有實際執行頁面原始碼")
        self.assertIn("_embedded_tool_block", self.source)
        self.assertNotIn("st.page_link(page", self.source,
                         "設定面板還在用 page_link 連到獨立頁面")

    def test_embedded_apis_are_neutralised(self):
        for needle in ("set_page_config", "switch_page", "st.dialog", "StopException", "expander"):
            self.assertIn(needle, self.source, f"內嵌渲染器沒處理 {needle}")

    def test_no_collapsibles_in_settings(self):
        # 使用者要求：設定裡不要折疊，全部改成正常框
        self.assertNotIn("with st.expander(", self.source,
                         "設定面板又出現折疊區；使用者要求全部改成正常框")
        self.assertIn("_plain_expander", self.source,
                      "內嵌舊頁的 expander 沒有被換成正常框")

    def test_two_fixed_frames_with_scroll(self):
        # 使用者要求：左右各一個框（選單一個框、內容一個框），固定大小，內容多就自己捲
        self.assertIn('key="settings_nav_frame"', self.source,
                      "左側選單沒有獨立固定框")
        self.assertIn('key="settings_body_frame"', self.source,
                      "右側內容沒有獨立固定框")
        self.assertGreaterEqual(self.source.count("st.container(height="), 2,
                                "兩個框都要固定高度（內容多時框內捲動）")

    def test_embedded_page_title_is_hidden(self):
        self.assertIn("_skip_first_heading", self.source,
                      "內嵌頁的大標題沒有被吞掉；會和設定頁標題打架")

    def test_embedded_flag_for_legacy_pages(self):
        self.assertIn('st.session_state["_embedded_tool"]', self.source)
        confirm = (ROOT / "st_pages" / "3_Confirm_Videos.py").read_text(encoding="utf-8")
        self.assertIn("_embedded_tool", confirm,
                      "3_Confirm 沒判斷內嵌旗標，抓取設定會重複出現兩份")

    def test_current_save_info_moved_to_top_line(self):
        # A：不再有「存檔」分類，改成彈窗最頂一行資訊
        self.assertIn("_render_top_info", self.source)
        self.assertNotIn('"cat:save"', self.source, "「存檔」分類應該已經取消")
        self.assertNotIn('"cat:theme"', self.source, "「外觀與模板」分類應該已合併進 ③ 剪輯")


class SettingsEntryWiringTest(unittest.TestCase):
    """設定入口在側欄左下、按了開彈窗；頁面與彈窗共用同一份面板，而且面板走熱載入。"""

    def test_sidebar_button_opens_dialog(self):
        src = APP.read_text(encoding="utf-8")
        self.assertIn('load_fresh("st_pages/_settings_panel.py").settings_dialog()', src,
                      "側欄按鈕沒有接上設定彈窗（或改回了會被快取的 import）")
        self.assertIn('key="open_settings"', src)

    def test_dialog_and_page_share_one_panel(self):
        panel = SETTINGS.read_text(encoding="utf-8")
        self.assertIn("@st.dialog", panel, "設定面板缺少 st.dialog 入口")
        self.assertIn("def settings_dialog", panel)
        page = SETTINGS_PAGE.read_text(encoding="utf-8")
        self.assertIn('load_fresh("st_pages/_settings_panel.py")', page,
                      "0_homepage.py 沒有走熱載入（改完會看到舊畫面）")
        self.assertIn("render_settings_panel()", page)

    def test_panel_lives_in_page_layer_not_utils(self):
        # 使用者要求：改完存檔就生效。放 utils/ 會被模組快取住，必須重啟。
        self.assertFalse((ROOT / "utils" / "SettingsPanel.py").exists(),
                         "設定面板又搬回 utils/ 了；那樣改完要重啟程式才看得到")
        self.assertTrue(SETTINGS.exists())


class NewSaveRoutingTest(unittest.TestCase):
    """① 存檔頁：不論新建或載入，下一步都去 ② 準備；旗標用後即清。"""

    @classmethod
    def setUpClass(cls):
        cls.source = SETUP.read_text(encoding="utf-8")

    def test_prepare_target_is_declared(self):
        self.assertIn("st_pages/2_Prepare.py", self.source,
                      "找不到 ② 準備的目標路徑")
        self.assertIn('"st_pages/2_Prepare.py" if _HAVE_PREPARE', self.source,
                      "缺少 2_Prepare.py 不存在時的降級")

    def test_loaded_save_also_goes_to_prepare(self):
        # 使用者要求：載入既有存檔後「下一步」也改去 ② 準備，不再看是不是新建
        self.assertIn("_go_prepare = _HAVE_PREPARE", self.source,
                      "下一步還在依「新建／載入」分岔；載入存檔也該去 ② 準備")
        self.assertNotIn("_save_just_created') and _HAVE_PREPARE", self.source)

    def test_flag_cleared_when_leaving(self):
        # 旗標是黏著的 session 值：不清掉的話，回存檔頁還顯示「建檔已完成」
        self.assertIn("st.session_state._save_just_created = False\n", self.source)


if __name__ == "__main__":
    unittest.main(verbosity=2)


