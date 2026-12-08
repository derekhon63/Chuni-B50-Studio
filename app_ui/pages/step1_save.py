"""① 存檔頁：存檔清單與切換（唯一入口）、建立新存檔、補產剪輯配置。

這一層只做版面與事件：讀輸入 → 呼叫單個 core 入口 → 回饋畫面。
切換存檔只留在這一頁（`core/save_index` 檔頭的設計取捨），其他頁面跟這裡的選擇走。
"""
from __future__ import annotations

from nicegui import ui

from app_ui import nav, widgets
from core import save_index, save_ops
from core.contracts import CoreError, NotReady

SOURCES = {"csv": "CSV／手填成績", "monkey": "油猴 JSON／CHUNITHM-NET 抓包"}
REGIONS = {"CN": "CN（國服）", "INT": "INT（國際服）", "JP": "JP（日服）"}
SERVERS = {"lxns": "lxns", "fish": "fish", "intr": "intr", "csv": "csv"}


def register(session, runner) -> None:
    @ui.page("/save")
    async def save_page():
        with nav.frame("① 存檔", session=session, active="/save"):
            status = ui.label("").classes("text-xs chugen-muted")
            result = ui.label("").classes("text-xs chugen-muted")

            @ui.refreshable
            def current_block() -> None:
                ui.label(f"目前存檔：{widgets.save_text(session)}").classes("text-sm")
                ui.label("切換存檔只在這頁；②③④⑤ 都跟著這裡的選擇走。").classes(
                    "text-xs chugen-muted")

            def select(username: str, save_id: str) -> None:
                session.select_save(username, save_id)
                widgets.remember_save(session)
                current_block.refresh()
                chips.refresh()
                status.set_text(f"已切換到 {username}/{save_id}")

            def on_reset() -> None:
                session.select_save("", "")
                save_index.clear_last_save(root=session.root)
                current_block.refresh()
                chips.refresh()
                status.set_text("已清除目前存檔（重整後不會自動挑一份）")

            def picker(entry: dict):
                def on_pick() -> None:
                    select(entry["username"], entry["save_id"])
                return on_pick

            @ui.refreshable
            def chips() -> None:
                entries = save_index.list_saves(root=session.root)
                with ui.row().classes("items-center gap-2 flex-wrap"):
                    ui.label(f"存檔（顯示 {len(entries)}）").classes("text-sm font-bold")
                    for entry in entries:
                        key = f"{entry['username']}/{entry['save_id']}"
                        active = key == widgets.save_text(session)
                        ui.button(key, on_click=picker(entry)).props(
                            "dense " + ("unelevated color=primary" if active
                                        else "outline color=primary"))
                    ui.button("重設", on_click=on_reset).props("dense flat")
                if not entries:
                    ui.label("還沒有存檔；下面表單建立第一份。").classes("text-xs chugen-muted")

            def _select_latest() -> None:
                entry = save_index.latest_entry(root=session.root)
                if entry:
                    select(entry["username"], entry["save_id"])

            with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
                ui.label("建立存檔").classes("text-sm font-bold")
                with ui.row().classes("w-full gap-3 items-center"):
                    user_input = ui.input("使用者名").classes("w-44")
                    source_select = ui.select(SOURCES, value="csv", label="來源").classes("w-64")
                    region_select = ui.select(REGIONS, value="CN", label="區服").classes("w-40")
                    server_select = ui.select(SERVERS, value="lxns", label="查分器").classes("w-32")
                    config_switch = ui.switch("同時產剪輯配置", value=True)
                text_input = ui.textarea(
                    "成績文字（第一行表頭會被略過；CSV 一行一首）"
                ).props("outlined autogrow").classes("w-full")

                async def on_parse() -> None:
                    text = text_input.value or ""
                    if not text.strip():
                        ui.notify("先貼成績文字", type="warning")
                        return
                    try:
                        records = await widgets.run_blocking(
                            save_ops.parse_records, source_select.value, text)
                    except (CoreError, NotReady) as exc:
                        widgets.notify_exception(exc)
                        return
                    except Exception as exc:  # noqa: BLE001 - 解析壞掉不能靜默
                        widgets.notify_exception(exc)
                        return
                    names = "、".join(
                        str(r.get("song_name") or r.get("id") or "?") for r in records[:5])
                    tail = "…" if len(records) > 5 else ""
                    result.set_text(f"解析到 {len(records)} 筆：{names}{tail}")

                async def on_create() -> None:
                    username = (user_input.value or "").strip()
                    text = text_input.value or ""
                    if not username or not text.strip():
                        ui.notify("使用者名與成績文字都要填", type="warning")
                        return
                    try:
                        created = await widgets.run_blocking(
                            save_ops.save_from_text, username, source_select.value, text,
                            region=region_select.value, server=server_select.value,
                            make_config=bool(config_switch.value), root=session.root)
                    except NotReady as exc:
                        ui.notify(f"存檔已建立，但剪輯配置還沒生成：{exc}", type="warning")
                        _select_latest()
                        return
                    except CoreError as exc:
                        widgets.notify_exception(exc)
                        return
                    except Exception as exc:  # noqa: BLE001 - 建檔壞掉不能靜默
                        widgets.notify_exception(exc)
                        return
                    select(created["username"], created["save_id"])
                    result.set_text(
                        f"已建立 {created['username']}/{created['save_id']}："
                        f"{created['record_count']} 筆")

                with ui.row().classes("items-center gap-2"):
                    ui.button("解析預覽", on_click=on_parse).props("dense")
                    ui.button("建立存檔", on_click=on_create).props(
                        "dense unelevated color=primary")

            with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
                ui.label("目前存檔").classes("text-sm font-bold")

                async def on_build_config() -> None:
                    try:
                        paths = widgets.paths_or_raise(session)
                        built = await widgets.run_blocking(
                            save_ops.build_video_config, paths)
                    except (CoreError, NotReady) as exc:
                        widgets.notify_exception(exc)
                        return
                    except Exception as exc:  # noqa: BLE001 - 產配置壞掉不能靜默
                        widgets.notify_exception(exc)
                        return
                    warnings = built.get("warnings") or []
                    result.set_text(
                        f"剪輯配置：{built.get('main_count', 0)} 段"
                        + (f"（警告 {len(warnings)} 條）" if warnings else ""))
                    ui.notify("剪輯配置已更新", type="positive")

                with ui.row().classes("items-center gap-2"):
                    ui.button("重新生成剪輯配置", on_click=on_build_config).props("dense")
                    ui.label("改過卡片／素材後才需要重跑；失敗會直接顯示原因。").classes(
                        "text-xs chugen-muted")

            current_block()
            chips()
            widgets.watch_save(session, current_block, chips)


__all__ = ["register"]
