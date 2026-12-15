"""② 準備頁的 B50 分數編輯彈窗（T2）：一份 DOM、多次 `open()`。

呼叫端的接線（`prepare.py` 下一階段做，這裡先把契約講清楚）：

    # 頁面 builder 內、**refreshable 之外**：整頁只建一次
    editor = prepare_score_panel.create_score_editor(session, on_saved=body.refresh)

    def on_edit_score() -> None:      # 具名回調，不准內聯 lambda
        editor.open()

    ui.button("改 B50 分數", on_click=on_edit_score)

為什麼要獨立成一支：`prepare.py` 的「① 模板與分數」卡在 `@ui.refreshable` 裡重畫，
彈窗若跟著重畫，每次都會在頁面上多掛一份 DOM（`confirm_dialog.py` 檔頭那條紅線）。
所以這裡把「建一次 dialog」與「每次換內容」分開：建構子建外殼，`open()` 只
`container.clear()` 再重建內容。

紅線（與 `ui_nicegui` 其餘檔案同一條）：
- 本檔不開檔、不解析 JSON、不算 Rating 公式；讀／寫只經 `core.b50_edit_ops`，
  Rating 一律呼叫 `core.page_utils.calculate_rating`，慢操作只走 `widgets.run_task`。
- 保存只送「真的有改動」的欄位，沒改就停在彈窗提示，不呼叫 core。
"""
from __future__ import annotations

import inspect

from nicegui import ui

from core import b50_edit_ops
from core.page_utils import calculate_rating
from ui_nicegui import i18n, status, widgets

SCORE_MAX = 1_010_000
# 難度：B50 只收 EXPERT(2)／MASTER(3)／ULTIMA(4)，key＝存檔的 level_index，value＝顯示字。
DIFFICULTY_LABELS = {2: "EXPERT", 3: "MASTER", 4: "ULTIMA"}
COMBO_OPTIONS = {"": "", "fullcombo": "fullcombo", "alljustice": "alljustice"}
CHAIN_OPTIONS = {"": "", "fullchain": "fullchain", "fullchain2": "fullchain2"}
NO_LEVEL_HINT = "prepare.score.no_level_hint"
SAVED_HINT = "prepare.score.saved_hint"
# `level`／`level_next` 留空視為「不改」：core 的 `_validate_field` 不接受 None。
BLANK_MEANS_KEEP = ("level", "level_next", "clip_id")


# ---------------------------------------------------------------- 小工具
def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value):
    """取浮點；空值／非數字回 None（數字欄位「留空」的語義，不是 0）。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value) -> str:
    return str(value if value is not None else "").strip()


def _same(old, new) -> bool:
    """兩值是否相同：數字按數值比（16 與 16.0 同值），其餘去空白後比字串。"""
    if isinstance(old, bool) or isinstance(new, bool):
        return old is new
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        return float(old) == float(new)
    if old is None or new is None:
        return _text(old) == _text(new)
    return str(old).strip() == str(new).strip()


def _option_key(value, options: dict) -> str:
    """把存檔值收斂成下拉可以表示的 key；未知值收成空字串（不會被誤寫回存檔）。"""
    key = _text(value)
    return key if key in options else ""


# ---------------------------------------------------------------- 編輯器
class ScoreEditor:
    """B50 成績編輯彈窗；一個實例＝頁面上一份 dialog，可重複 `open()`。

    資料只有一個來源：`core.b50_edit_ops`。清單在 `open()` 時用 `run_task` 重讀
    （存檔可能被別的入口改過），表單只建一次，換曲只換 widget 的值，不重建 DOM。
    """

    def __init__(self, session, on_saved=None) -> None:
        self.session = session
        self._on_saved = on_saved
        self._records: list[dict] = []
        self._index: int | None = None
        self._requested: int | None = None
        self._baseline: dict = {}
        self._filling = False
        self._loading = False
        self._dialog = None
        self._container = None
        self._build_shell()

    @property
    def lang(self) -> str:
        return self.session.language

    # ------------------------------------------------------------ 對外
    def open(self, index=None) -> None:
        """打開彈窗並重讀清單；`index` 是要定位的清單位置（None＝第一筆）。"""
        self._build_shell()
        self._requested = index
        self._records = []
        self._index = None
        self._show_error("")
        self._show_notice("")
        self._container.clear()
        with self._container:
            ui.label(i18n.t("prepare.score.loading", self.lang)).classes("text-xs wb-muted")
        self._dialog.open()
        if self._loading:
            return
        self._loading = True
        # 清單要走執行緒池（run_task），不能在同步的 open() 裡 await；
        # timer 掛在 dialog 底下（client.layout），不會被頁面的 refreshable 回收。
        with self._dialog:
            ui.timer(0.05, self._load, once=True)

    # ------------------------------------------------------------ 外殼
    def _build_shell(self) -> None:
        """建立（或重建）彈窗外殼：dialog＋內容容器＋錯誤／提示列。"""
        if self._dialog is not None and not self._dialog.is_deleted:
            return
        self._dialog = ui.dialog().props("persistent")
        with self._dialog, ui.card().props("flat").classes("wb-dialog-card w-[42rem] max-w-[92vw] px-4 py-3 gap-2"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label(i18n.t("prepare.score.title", self.lang)).classes(
                    "text-sm font-bold")
                ui.space()
                ui.button(i18n.t("common.close", self.lang),
                          on_click=self._close).props("dense flat no-caps")
            self._container = ui.column().classes("w-full gap-2 min-w-0")
            self._error = ui.label("").classes(
                "text-xs wb-err whitespace-pre-line break-words min-w-0")
            self._notice = ui.label("").classes(
                "text-xs wb-muted whitespace-pre-line break-words min-w-0")
            self._error.set_visibility(False)
            self._notice.set_visibility(False)

    def _close(self) -> None:
        self._dialog.close()
    # ------------------------------------------------------------ 讀清單
    async def _load(self) -> None:
        """讀成績清單（經 `run_task`）；成功才建表單，失敗只顯示錯誤列。"""
        self._loading = False
        paths = self.session.paths()
        if not paths:
            self._show_load_error(i18n.t("common.no_save", self.lang))
            return
        result = await widgets.run_task(self.session,
                                        i18n.t("prepare.score.load_task", self.lang),
                                        b50_edit_ops.load_b50_records, dict(paths))
        if not widgets.ui_alive():
            return
        if not result["ok"]:
            self._show_load_error(str(result["error"]))
            return
        self._records = [rec for rec in (result["result"] or [])]
        if not self._records:
            self._show_load_error(i18n.t("prepare.score.no_records", self.lang))
            return
        self._build()
        self._fill(self._requested)

    def _show_load_error(self, text: str) -> None:
        """清單讀不到：內容區只留一行紅字，沒有表單可填。"""
        self._records = []
        self._container.clear()
        with self._container:
            ui.label(i18n.t("prepare.score.load_failed", self.lang, error=text)).classes(
                "text-xs wb-err whitespace-normal break-words min-w-0")

    # ------------------------------------------------------------ 表單
    def _build(self) -> None:
        """建一次表單（清單讀到之後）；之後換曲只改 `value`，不重建 DOM。"""
        lang = self.lang
        empty = i18n.t("common.empty", lang)
        combo_options = {**COMBO_OPTIONS, "": empty}
        chain_options = {**CHAIN_OPTIONS, "": empty}
        self._container.clear()
        with self._container:
            self._song = ui.select(self._song_options(), label=i18n.t(
                "prepare.score.song", lang), on_change=self._on_song_change).classes(
                "w-full").props("dense")
            with ui.row().classes("w-full gap-2 flex-wrap items-start"):
                self._difficulty = ui.select(
                    DIFFICULTY_LABELS, label=i18n.t("prepare.score.difficulty", lang),
                    on_change=self._on_rating_input).classes("w-32").props("dense")
                self._score = ui.number(label=i18n.t("prepare.score.score", lang), value=0,
                                        min=0, max=SCORE_MAX, step=100, format="%d",
                                        on_change=self._on_rating_input).classes(
                    "w-40").props("dense")
                self._level = ui.number(label=i18n.t("prepare.score.level", lang), step=0.1,
                                        on_change=self._on_rating_input).classes(
                    "w-32").props("dense")
                self._level_next = ui.number(
                    label=i18n.t("prepare.score.level_next", lang), step=0.1).classes(
                    "w-32").props("dense")
            with ui.row().classes("w-full gap-2 flex-wrap items-start"):
                self._clip = ui.input(label="clip_id").classes("w-56").props("dense")
                self._combo = ui.select(combo_options, label="Combo").classes(
                    "w-40").props("dense")
                self._chain = ui.select(chain_options, label="Chain").classes(
                    "w-40").props("dense")
                self._plays = ui.number(label=i18n.t("prepare.score.play_count", lang),
                                        value=0, min=0, step=1, format="%d").classes(
                    "w-32").props("dense")
            self._rating = ui.label(i18n.t(NO_LEVEL_HINT, lang)).classes("text-xs wb-info")
            self._level_note = ui.label("").classes("text-[11px] wb-muted")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(i18n.t("common.cancel", lang),
                          on_click=self._close).props("dense flat no-caps")
                ui.button(i18n.t("common.save_changes", lang), on_click=self._save).props(
                    "dense unelevated color=primary no-caps")
    def _song_options(self) -> dict:
        """選曲下拉：`曲名｜難度｜分數`，value 是清單位置（core 的 index）。"""
        options = {}
        for i, record in enumerate(self._records):
            item = record if isinstance(record, dict) else {}
            name = _text(item.get("song_name")) or i18n.t(
                "prepare.score.record_no", self.lang, number=i + 1)
            difficulty = DIFFICULTY_LABELS.get(item.get("level_index"), "—")
            options[i] = f"{name}｜{difficulty}｜{_as_int(item.get('score'), 0)}"
        return options

    def _fill(self, index) -> None:
        """把第 `index` 筆載進表單（programmatic 賦值也會觸發 on_change，用 _filling 擋）。"""
        records = self._records or []
        if not records:
            return
        index = max(0, min(_as_int(index, 0), len(records) - 1))
        record = records[index] if isinstance(records[index], dict) else {}
        level_index = record.get("level_index")
        if level_index not in DIFFICULTY_LABELS:
            level_index = 3
        self._index = index
        self._filling = True
        try:
            self._song.value = index
            self._difficulty.value = level_index
            self._score.value = _as_int(record.get("score"), 0)
            self._level.value = _as_float(record.get("level"))
            self._level_next.value = _as_float(record.get("level_next"))
            self._clip.value = _text(record.get("clip_id"))
            self._combo.value = _option_key(record.get("full_combo"), COMBO_OPTIONS)
            self._chain.value = _option_key(record.get("full_chain"), CHAIN_OPTIONS)
            self._plays.value = _as_int(record.get("play_count"), 0)
        finally:
            self._filling = False
        # baseline 是「送表單時的值」，不是原記錄的值：下拉表示不了的值（例如未知的
        # full_combo）收成空字串，使用者沒動它就不會把那個值洗掉。
        self._baseline = {
            "level_index": level_index,
            "score": self._score.value,
            "level": self._level.value,
            "level_next": self._level_next.value,
            "clip_id": self._clip.value,
            "full_combo": self._combo.value or "",
            "full_chain": self._chain.value or "",
            "play_count": self._plays.value,
        }
        self._show_error("")
        self._show_notice("")
        self._refresh_rating()

    # ------------------------------------------------------------ 預覽
    def _on_song_change(self, event) -> None:
        """換曲：只換欄位的值，不重建 DOM（免得在 select 的事件處理裡拆掉它自己）。"""
        if self._filling:
            return
        value = getattr(event, "value", event)
        if value is None:
            return
        self._fill(value)

    def _on_rating_input(self, _event=None) -> None:
        """分數／難度／手填等級變動 → 重算預覽（公式一律 core）。"""
        if self._filling:
            return
        self._refresh_rating()

    def _refresh_rating(self) -> None:
        """`calculate_rating(分數, 等級)`：優先用「等級 level」手填值，留空才回退存檔原值。"""
        constant = _as_float(getattr(self._level, "value", None))
        from_saved = constant is None
        if from_saved:
            constant = (self._baseline or {}).get("level")
        score = _as_int(getattr(self._score, "value", 0), 0)
        if not isinstance(constant, (int, float)) or isinstance(constant, bool) \
                or float(constant) <= 0:
            self._rating.text = i18n.t(NO_LEVEL_HINT, self.lang)
            self._level_note.text = i18n.t("prepare.score.level_empty_hint", self.lang)
            return
        rating = calculate_rating(score, float(constant))
        self._rating.text = i18n.t("prepare.score.rating_preview", self.lang,
                                   rating=rating)
        if from_saved:
            self._level_note.text = i18n.t(
                "prepare.score.rating_saved", self.lang, level=float(constant))
            return
        self._level_note.text = i18n.t(
            "prepare.score.rating_manual", self.lang, level=float(constant))

    # ------------------------------------------------------------ 保存
    def _changed_fields(self) -> dict:
        """只回「和表單載入值不同」的欄位；空白的 level／clip_id 視為不改。"""
        base = self._baseline or {}
        current = {
            "level_index": _as_int(getattr(self._difficulty, "value", None),
                                  base.get("level_index", 3)),
            "score": _as_int(getattr(self._score, "value", None), base.get("score", 0)),
            "level": _as_float(getattr(self._level, "value", None)),
            "level_next": _as_float(getattr(self._level_next, "value", None)),
            "clip_id": _text(getattr(self._clip, "value", "")),
            "full_combo": _text(getattr(self._combo, "value", "")) or None,
            "full_chain": _text(getattr(self._chain, "value", "")) or None,
            "play_count": _as_int(getattr(self._plays, "value", None),
                                  base.get("play_count", 0)),
        }
        patch = {}
        for key, value in current.items():
            if key in BLANK_MEANS_KEEP and value in (None, ""):
                continue
            if not _same(base.get(key), value):
                patch[key] = value
        return patch

    async def _save(self) -> None:
        """保存：只送有改動的欄位；失敗留在彈窗顯示錯誤，成功才關閉並回呼。"""
        if self._index is None:
            return
        patch = self._changed_fields()
        if not patch:
            self._show_notice(i18n.t("prepare.score.no_changes", self.lang))
            return
        paths = self.session.paths()
        if not paths:
            self._show_error(i18n.t("common.no_save", self.lang))
            return
        result = await widgets.run_task(self.session,
                                        i18n.t("prepare.score.save_task", self.lang),
                                        b50_edit_ops.update_b50_record,
                                        dict(paths), self._index, patch)
        if not result["ok"]:
            self._show_error(str(result["error"]))
            return
        payload = dict(result["result"] or {})
        record = dict(payload.get("record") or {})
        title = _text(record.get("song_name")) or i18n.t(
            "prepare.score.record_no", self.lang, number=self._index + 1)
        self.session.log(i18n.t("prepare.score.log_saved", self.lang, title=title,
                                rating=payload.get("rating")), "ok")
        widgets.notify_safe(i18n.t(SAVED_HINT, self.lang), type="positive")
        status.forget(self.session)
        self._dialog.close()
        await self._saved()

    async def _saved(self) -> None:
        """呼叫 `on_saved`：可為 sync 函式、async 函式或 refreshable（取其 `.refresh`）。"""
        target = self._on_saved
        if target is None:
            return
        refresh = getattr(target, "refresh", None)
        callback = refresh if callable(refresh) else target
        if not callable(callback):
            return
        outcome = callback()
        if inspect.isawaitable(outcome):
            await outcome

    # ------------------------------------------------------------ 訊息列
    def _show_error(self, text: str) -> None:
        message = str(text or "")
        self._error.text = message
        self._error.set_visibility(bool(message))

    def _show_notice(self, text: str) -> None:
        message = str(text or "")
        self._notice.text = message
        self._notice.set_visibility(bool(message))


def create_score_editor(session, on_saved=None) -> ScoreEditor:
    """建一份成績編輯器：**整頁只呼叫一次**（頁面 builder，不要放進 refreshable）。

    `on_saved` 是保存成功後的收尾回呼（通常是 `body.refresh`，也可以是 async 函式）；
    回傳的實例可重複 `open()`，每次打開都會重讀清單。
    """
    return ScoreEditor(session, on_saved=on_saved)


__all__ = ["ScoreEditor", "create_score_editor"]
