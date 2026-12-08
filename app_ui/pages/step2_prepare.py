"""② 準備頁：卡片與素材的計畫、一鍵生成、進度。

業務全部在 `core.prepare_ops`（卡片 `card_jobs`、素材 `prepare_jobs`）；這一層只把
計畫畫成統計卡、把長任務丟執行緒池、進度讀 `save_manifest.run`。
執行中不擋第二次點擊（core 自己有 `_require_idle`），但 UI 會先給提示，避免連點堆任務。
"""
from __future__ import annotations

from nicegui import ui

from app_ui import nav, widgets
from core import prepare_ops
from core.contracts import CoreError, NotReady


def _one(kind: str, block: dict) -> str:
    counts = block.get("counts") or {}
    text = (f"{kind} total {block.get('total', 0)}｜ok {counts.get('ok', 0)}"
            f"｜skipped {counts.get('skipped', 0)}｜failed {counts.get('failed', 0)}")
    failed = block.get("failed") or []
    if failed:
        names = "、".join(str((item or {}).get("key") or "?") for item in failed[:5])
        text += f"（{names}）"
    return text


def _summary(result) -> str:
    """把 prepare_ops 的單項／全部結果收成一行人話。"""
    if not isinstance(result, dict):
        return "完成"
    if "kind" in result:
        return _one(str(result.get("kind") or ""), result)
    return "；".join(_one(str(kind), block) for kind, block in result.items()
                     if isinstance(block, dict))


def register(session, runner) -> None:
    @ui.page("/prepare")
    async def prepare_page():
        with nav.frame("② 準備", session=session, active="/prepare"):
            busy = {"on": False}
            status = ui.label("").classes("text-xs chugen-muted")

            @ui.refreshable
            async def plan_block() -> None:
                paths = session.paths()
                with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
                    if not paths:
                        ui.label("尚未選擇存檔，先到「① 存檔」選一份。").classes("text-sm")
                        return
                    try:
                        plan = await widgets.run_blocking(
                            prepare_ops.plan, dict(paths),
                            force=bool(force_switch.value),
                            limit=widgets.limit_or_none(limit_input.value))
                    except NotReady as exc:
                        ui.label(f"還沒就緒：{exc}").classes("text-sm text-amber-300")
                        return
                    except CoreError as exc:
                        ui.label(f"計畫讀取失敗：{exc.message}").classes("text-sm text-red-300")
                        return
                    cards = plan.get("cards") or {}
                    videos = plan.get("videos") or {}
                    widgets.stat_row([
                        ("曲目", plan.get("total", 0)),
                        ("本次目標", plan.get("targets", 0)),
                        ("卡片待生成", cards.get("to_generate", 0)),
                        ("卡片已存在", cards.get("existing", 0)),
                        ("素材完成", videos.get("ok", 0)),
                        ("素材缺", videos.get("missing", 0)),
                        ("無來源", videos.get("no_source", 0)),
                    ])
                    versions = "／".join(cards.get("versions") or []) or "—"
                    ui.label(f"階段：{plan.get('stage_label') or plan.get('stage') or '—'}"
                             f"｜版本：{versions}").classes("text-sm")
                    for line in (plan.get("details") or [])[:8]:
                        ui.label(f"· {line}").classes("text-xs chugen-muted")

            async def _run(kind: str, fn, **kwargs) -> None:
                if busy["on"]:
                    ui.notify("已經有一個工作在跑，等它結束或看下面的進度", type="warning")
                    return
                busy["on"] = True
                status.set_text(f"{kind}：執行中…（進度看下面）")
                try:
                    paths = widgets.paths_or_raise(session)
                    result = await widgets.run_blocking(fn, paths, **kwargs)
                except (CoreError, NotReady) as exc:
                    widgets.notify_exception(exc)
                    status.set_text(f"{kind}：失敗（{exc}）")
                    return
                except Exception as exc:  # noqa: BLE001 - 不讓畫面停在「執行中」的假狀態
                    widgets.notify_exception(exc)
                    status.set_text(f"{kind}：未預期錯誤（{exc}）")
                    return
                finally:
                    busy["on"] = False
                    plan_block.refresh()
                status.set_text(f"{kind}：{_summary(result)}")
                ui.notify(f"{kind}完成", type="positive")

            with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
                with ui.row().classes("items-center gap-4"):
                    force_switch = ui.switch("重畫卡片（忽略既有）", value=False)
                    limit_input = ui.number("只做前 N 首", value=None, min=1, precision=0) \
                        .classes("w-36")
                    ui.label("留空＝全部；素材重跑只補缺的。").classes("text-xs chugen-muted")

                async def on_cards() -> None:
                    await _run("生成卡片", prepare_ops.run_cards,
                               force=bool(force_switch.value),
                               limit=widgets.limit_or_none(limit_input.value))

                async def on_videos() -> None:
                    await _run("補素材", prepare_ops.run_videos,
                               limit=widgets.limit_or_none(limit_input.value))

                async def on_all() -> None:
                    await _run("全部跑", prepare_ops.prepare_all,
                               force=bool(force_switch.value),
                               limit=widgets.limit_or_none(limit_input.value))

                with ui.row().classes("items-center gap-2"):
                    ui.button("重新讀計畫", on_click=plan_block.refresh).props("dense")
                    ui.button("生成卡片", on_click=on_cards).props("dense")
                    ui.button("補素材", on_click=on_videos).props("dense")
                    ui.button("全部跑", on_click=on_all).props("dense unelevated color=primary")

            await plan_block()
            widgets.progress_panel(session)
            widgets.watch_save(session, plan_block)


__all__ = ["register"]
