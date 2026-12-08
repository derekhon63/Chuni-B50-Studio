"""chu-gen-v2 功能入口：命令列。

硬規則：這裡不准 import streamlit、nicegui、utils（tests/test_no_ui_imports.py 會擋）。
每一項功能都要能在這裡單獨跑完，UI 只是它的另一層殼。

用法：
    python cli.py doctor
    python cli.py saves list
    python cli.py timeline summary --save player/20261207_144740
    python cli.py timeline show    --save latest --section main
    python cli.py timeline set     --save latest --section main --index 0 --start 3 --end 12
    python cli.py timeline move    --save latest --section main --index 3 --delta -1
    python cli.py timeline delete  --save latest --section main --index 3
    python cli.py timeline resize  --save latest --section main --index 3 --duration 8
    python cli.py timeline reorder --save latest --section main --from 0 --to 2
    python cli.py timeline split-text --save latest --section main --index 3 --seg 0

資料根：core.paths.DATA_ROOT（環境變數 CHUGEN_DATA_ROOT → global_config.yaml 的 DATA_ROOT）。
舊存檔內的相對路徑靠進場時 chdir 到資料根成立，離開時會還原。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from core import paths as core_paths
from core.contracts import CoreError, NotReady

SECTIONS = ("main", "intro", "ending")


def _emit(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _fail(message: str, code: int = 1) -> int:
    print(f"錯誤：{message}", file=sys.stderr)
    return code


class _DataRoot:
    """進場 chdir 到資料根，離開還原（過渡期相容舊存檔的相對路徑）。"""

    def __enter__(self):
        if not os.path.isdir(core_paths.DATA_ROOT):
            raise CoreError(
                "data_root_missing",
                f"資料根不存在：{core_paths.DATA_ROOT}。"
                "請設定環境變數 CHUGEN_DATA_ROOT 或 global_config.yaml 的 DATA_ROOT。",
            )
        self._previous = core_paths.enter_data_root()
        return core_paths.DATA_ROOT

    def __exit__(self, exc_type, exc, tb):
        os.chdir(self._previous)
        return False


def _resolve_save(value: str) -> dict:
    """把 --save 的值解析成存檔條目：接受 user/saveid、純 saveid、或 latest。"""
    from core import save_index

    if not value:
        raise CoreError("missing_save", "缺少 --save（格式 user/saveid 或 latest）")
    if value == "latest":
        entry = save_index.latest_entry()
        if not entry:
            raise NotReady("找不到任何存檔（b30_datas 底下沒有合形狀的存檔目錄）")
        return entry
    if "/" in value or "\\" in value:
        username, save_id = value.replace("\\", "/").split("/", 1)
        entry = save_index.entry_for(username, save_id)
    else:
        entry = None
        for candidate in save_index.list_saves():
            if candidate["save_id"] == value:
                entry = candidate
                break
    if not entry:
        raise CoreError("save_not_found", f"找不到存檔：{value}")
    return entry


def _load_timeline(entry: dict) -> tuple[str, dict]:
    from core import timeline_ops

    config_path = entry["paths"]["video_config"]
    video_config = timeline_ops.load_video_config(config_path)
    return config_path, video_config


def _save_timeline(config_path: str, video_config: dict) -> None:
    from core import timeline_ops

    timeline_ops.save_video_config(config_path, video_config)


# ---------------------------------------------------------------- doctor


def cmd_doctor(args) -> int:
    from importlib import util

    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    check("python_3.13.15", version == "3.13.15", f"目前 {version}")
    check("streamlit_absent", util.find_spec("streamlit") is None,
          "streamlit 不該存在（v2 已不裝）")
    check("nicegui_present", util.find_spec("nicegui") is not None,
          "app_ui 之後要用（core/cli 不 import 它）")

    data_root = core_paths.DATA_ROOT
    root_ok = os.path.isdir(data_root)
    check("data_root", root_ok, data_root)
    if root_ok:
        check("data_root/b30_datas", os.path.isdir(os.path.join(data_root, "b30_datas")))
        check("data_root/music_datasets", os.path.isdir(os.path.join(data_root, "music_datasets")))

    try:
        from core.ffmpeg import get_ffmpeg_binary

        check("ffmpeg", True, get_ffmpeg_binary("ffmpeg"))
    except Exception as exc:  # noqa: BLE001 - doctor 要把失敗轉成人看得懂的一行
        check("ffmpeg", False, str(exc))

    try:
        from core import save_index

        with _DataRoot():
            saves = save_index.list_saves()
        check("saves", True, f"{len(saves)} 份")
    except Exception as exc:  # noqa: BLE001
        saves = []
        check("saves", False, str(exc))

    _emit({"ok": all(c["ok"] for c in checks), "data_root": data_root, "checks": checks})
    if saves:
        for entry in saves[:20]:
            print(f"  save: {entry['username']}/{entry['save_id']}")
    return 0 if all(c["ok"] for c in checks) else 1


# ---------------------------------------------------------------- saves


def cmd_saves_list(args) -> int:
    from core import save_index

    with _DataRoot():
        entries = save_index.list_saves()
    _emit([{"username": e["username"], "save_id": e["save_id"]} for e in entries])
    return 0


# ---------------------------------------------------------------- timeline


def cmd_timeline_summary(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        _, video_config = _load_timeline(entry)
    summary = timeline_ops.calc_timeline_summary(video_config)
    summary["save"] = f"{entry['username']}/{entry['save_id']}"
    _emit(summary)
    return 0


def cmd_timeline_show(args) -> int:
    with _DataRoot():
        entry = _resolve_save(args.save)
        _, video_config = _load_timeline(entry)
    if args.section:
        section = args.section
        items = video_config.get(section) or []
        if args.index is not None:
            if not (0 <= args.index < len(items)):
                raise CoreError("index_out_of_range",
                                f"{section} 只有 {len(items)} 段，索引 {args.index} 超界")
            _emit(items[args.index])
            return 0
        _emit(items)
        return 0
    _emit(video_config)
    return 0


def cmd_timeline_set(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        config_path, video_config = _load_timeline(entry)
        changed = timeline_ops.set_clip_range(
            video_config, args.section, args.index,
            start=args.start, end=args.end, duration=args.duration,
        )
        _save_timeline(config_path, video_config)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "section": args.section,
           "index": args.index, "clip": changed})
    return 0


def cmd_timeline_move(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        config_path, video_config = _load_timeline(entry)
        if args.section == "main":
            new_index = timeline_ops.move_main_clip(video_config, args.index, args.delta)
        else:
            new_index = timeline_ops.move_oped_page(video_config, args.section, args.index, args.delta)
        _save_timeline(config_path, video_config)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "from": args.index,
           "to": new_index})
    return 0


def cmd_timeline_delete(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        config_path, video_config = _load_timeline(entry)
        if args.section == "main":
            removed = timeline_ops.delete_main_clip(video_config, args.index)
        else:
            removed = timeline_ops.delete_oped_page(video_config, args.section, args.index)
        _save_timeline(config_path, video_config)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "removed_index": removed})
    return 0


def cmd_timeline_resize(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        config_path, video_config = _load_timeline(entry)
        new_duration = timeline_ops.resize_section_clip(
            video_config, args.section, args.index, args.duration)
        _save_timeline(config_path, video_config)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "duration": new_duration})
    return 0


def cmd_timeline_reorder(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        config_path, video_config = _load_timeline(entry)
        new_index = timeline_ops.reorder_section_clip(
            video_config, args.section, args.from_index, args.to_index)
        _save_timeline(config_path, video_config)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "to": new_index})
    return 0


def cmd_timeline_split_text(args) -> int:
    from core import timeline_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        config_path, video_config = _load_timeline(entry)
        new_index = timeline_ops.split_clip_text_segment(
            video_config, args.section, args.index, args.seg)
        _save_timeline(config_path, video_config)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "new_index": new_index})
    return 0


def cmd_preview(args) -> int:
    """合成監視器的單幀預覽圖（與出片同樣的圖層座標，證明預覽邏輯不黏 UI）。"""
    from core import preview

    # 相對的輸出路徑要以「使用者執行 cli 的目錄」為準；進場後 cwd 會切到資料根，
    # 那時再 abspath 會把圖寫進資料根（實測踩過：一度寫進凍結舊倉庫的 _tmp）。
    caller_cwd = os.getcwd()

    with _DataRoot():
        entry = _resolve_save(args.save)
        _, video_config = _load_timeline(entry)
        items = video_config.get(args.section) or []
        if not (0 <= args.index < len(items)):
            raise CoreError("index_out_of_range",
                            f"{args.section} 只有 {len(items)} 段，索引 {args.index} 超界")
        item = items[args.index]
        style_path = entry["paths"].get("custom_style") or ""
        style_cfg = preview.load_style_config(style_path)
        text_val = str(item.get("text") or "")
        jpeg, width, height = preview.compose_program_frame(
            item, args.section, style_cfg, text_val,
            preview_sec=args.at, max_w=args.max_w,
        )
        if args.out:
            out_path = args.out if os.path.isabs(args.out) else os.path.join(caller_cwd, args.out)
        else:
            out_path = os.path.join(
                core_paths.APP_ROOT, "_tmp",
                f"preview_{entry['username']}_{entry['save_id']}_{args.section}_{args.index}.jpg")
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(jpeg)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "section": args.section,
           "index": args.index, "out": out_path, "width": width, "height": height,
           "bytes": len(jpeg)})
    return 0


def _prepare_progress(kind: str, done: int, total: int, key: str, status: str,
                      reason: str = "") -> None:
    """把逐首進度印到 stderr（stdout 留給 JSON 結果）。"""
    tail = f" · {reason}" if reason else ""
    print(f"[{kind}] {done}/{total} {key} {status}{tail}", file=sys.stderr, flush=True)


def cmd_prepare_plan(args) -> int:
    from core import prepare_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        result = prepare_ops.plan(entry["paths"], force=args.force, limit=args.limit)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "plan": result})
    return 0


def cmd_prepare_run(args) -> int:
    from core import prepare_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        paths = entry["paths"]
        if args.dry_run:
            result = prepare_ops.plan(paths, force=args.force, limit=args.limit)
            _emit({"save": f"{entry['username']}/{entry['save_id']}",
                   "dry_run": True, "plan": result})
            return 0
        if args.prepare_command == "cards":
            result = prepare_ops.run_cards(
                paths, force=args.force, limit=args.limit, on_progress=_prepare_progress)
        elif args.prepare_command == "videos":
            result = prepare_ops.run_videos(
                paths, limit=args.limit, on_progress=_prepare_progress)
        else:
            result = prepare_ops.prepare_all(
                paths, force=args.force, limit=args.limit, on_progress=_prepare_progress)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "result": result})
    return 0


# ---------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="chu-gen-v2 功能入口（不依賴任何 UI 框架）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="環境／資料根／存檔自檢")
    p.set_defaults(func=cmd_doctor)

    saves = sub.add_parser("saves", help="存檔")
    saves_sub = saves.add_subparsers(dest="saves_command", required=True)
    p = saves_sub.add_parser("list", help="列出全部存檔")
    p.set_defaults(func=cmd_saves_list)

    timeline = sub.add_parser("timeline", help="③ 剪輯：時間軸資料操作")
    tsub = timeline.add_subparsers(dest="timeline_command", required=True)

    def add_common(p):
        p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")

    p = tsub.add_parser("summary", help="時間軸統計")
    add_common(p)
    p.set_defaults(func=cmd_timeline_summary)

    p = tsub.add_parser("show", help="顯示時間軸內容")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, default=None)
    p.add_argument("--index", type=int, default=None)
    p.set_defaults(func=cmd_timeline_show)

    p = tsub.add_parser("set", help="改一段的入出點／時長")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, required=True)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--start", type=float, default=None)
    p.add_argument("--end", type=float, default=None)
    p.add_argument("--duration", type=int, default=None)
    p.set_defaults(func=cmd_timeline_set)

    p = tsub.add_parser("move", help="上下移動一段")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, required=True)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--delta", type=int, required=True)
    p.set_defaults(func=cmd_timeline_move)

    p = tsub.add_parser("delete", help="刪除一段")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, required=True)
    p.add_argument("--index", type=int, required=True)
    p.set_defaults(func=cmd_timeline_delete)

    p = tsub.add_parser("resize", help="改一段的時長")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, required=True)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--duration", type=int, required=True)
    p.set_defaults(func=cmd_timeline_resize)

    p = tsub.add_parser("reorder", help="把一段搬到指定位置")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, required=True)
    p.add_argument("--from", dest="from_index", type=int, required=True)
    p.add_argument("--to", dest="to_index", type=int, required=True)
    p.set_defaults(func=cmd_timeline_reorder)

    p = tsub.add_parser("split-text", help="把一段的文字分段再切一段")
    add_common(p)
    p.add_argument("--section", choices=SECTIONS, required=True)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--seg", type=int, default=0)
    p.set_defaults(func=cmd_timeline_split_text)

    preview = sub.add_parser("preview", help="合成監視器單幀預覽圖（JPEG）")
    preview.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    preview.add_argument("--section", choices=SECTIONS, default="main")
    preview.add_argument("--index", type=int, default=0)
    preview.add_argument("--at", type=float, default=None, help="取第幾秒的畫面（預設用 clip 的 start）")
    preview.add_argument("--max-w", type=int, default=960, help="輸出寬度（預設 960）")
    preview.add_argument("--out", default=None, help="輸出路徑（預設 _tmp/preview_*.jpg）")
    preview.set_defaults(func=cmd_preview)

    prepare = sub.add_parser("prepare", help="② 準備：卡片與素材")
    psub = prepare.add_subparsers(dest="prepare_command", required=True)

    p = psub.add_parser("plan", help="逐首待辦與目前階段（唯讀）")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--force", action="store_true", help="忽略既有卡片，全部重畫")
    p.add_argument("--limit", type=int, default=None, help="只處理前 N 首")
    p.set_defaults(func=cmd_prepare_plan)

    for name, help_text in (("cards", "生成成績板卡片"),
                            ("videos", "逐首補素材（下載）"),
                            ("all", "先卡片再素材")):
        p = psub.add_parser(name, help=help_text)
        p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
        p.add_argument("--force", action="store_true", help="卡片：忽略既有，全部重畫")
        p.add_argument("--limit", type=int, default=None, help="只處理前 N 首")
        p.add_argument("--dry-run", action="store_true", help="只印計畫，不真的跑")
        p.set_defaults(func=cmd_prepare_run)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except NotReady as exc:
        return _fail(f"還沒就緒：{exc.reason} {exc.hint}".strip())
    except CoreError as exc:
        return _fail(exc.message)
    except KeyboardInterrupt:
        return _fail("已中斷", 130)


if __name__ == "__main__":
    sys.exit(main())
