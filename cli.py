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


# ---------------------------------------------------------------- save


def _read_text_arg(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def cmd_save_sources(args) -> int:
    from core import save_ops

    _emit(save_ops.list_sources())
    return 0


def cmd_save_parse(args) -> int:
    from core import save_ops

    records = save_ops.parse_records(args.source, _read_text_arg(args.file))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(records, handle, ensure_ascii=False, indent=2)
    _emit({"count": len(records), "out": args.out, "records": records if not args.out else []})
    return 0


def cmd_save_create(args) -> int:
    from core import save_ops

    text = _read_text_arg(args.file)
    root = os.path.abspath(args.root) if args.root else None
    kwargs = dict(save_id=args.save_id, region=args.region, server=args.server,
                  theme=args.theme, make_config=not args.no_config, root=root)
    if root is None:
        with _DataRoot():
            result = save_ops.save_from_text(args.user, args.source, text, **kwargs)
    else:
        result = save_ops.save_from_text(args.user, args.source, text, **kwargs)
    saved = f"{result.get('username')}/{result.get('save_id')}"
    _emit({"save": saved, **{k: v for k, v in result.items() if k not in ("username", "save_id")}})
    return 0


def cmd_save_config(args) -> int:
    from core import save_ops

    interval = None
    if args.start_min is not None or args.start_max is not None:
        interval = [args.start_min if args.start_min is not None else args.start_max,
                    args.start_max if args.start_max is not None else args.start_min]
    with _DataRoot():
        entry = _resolve_save(args.save)
        result = save_ops.build_video_config(
            entry["paths"], clip_start_interval=interval, clip_play_time=args.play_time)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", **result})
    return 0


# ---------------------------------------------------------------- export


def _export_progress(*args) -> None:
    print("[export]", *args, file=sys.stderr, flush=True)


def cmd_export_plan(args) -> int:
    from core import export_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        result = export_ops.plan(entry["paths"], force=args.force)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "plan": result})
    return 0


def cmd_export_run(args) -> int:
    from core import export_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        paths = entry["paths"]
        what = args.export_command
        if what == "bake":
            result = export_ops.bake_backgrounds(
                paths, force=args.force, on_progress=_export_progress)
        elif what == "render":
            result = export_ops.render_clips(
                paths, force=args.force, limit=args.limit, threads=args.threads,
                on_progress=_export_progress)
        elif what == "combine":
            result = export_ops.combine(paths, on_progress=_export_progress)
        else:
            result = export_ops.export_all(
                paths, force=args.force, on_progress=_export_progress)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", "result": result})
    # 失敗要讓 shell 看得見：逐段失敗／整體 ok=false 都回非零，不要讓自動化誤判成功。
    failed = result.get("failed")
    if isinstance(failed, list):
        return 1 if failed else 0
    if result.get("ok") is False:
        return 1
    return 0


# ---------------------------------------------------------------- settings


def _parse_settings_pairs(pairs) -> dict:
    parsed: dict = {}
    for raw in pairs or []:
        if "=" not in str(raw):
            raise CoreError("invalid_argument", f"--set 需要 key=value 形式（收到 {raw!r}）")
        key, value = str(raw).split("=", 1)
        key, value = key.strip(), value.strip()
        try:
            parsed[key] = json.loads(value)
        except (TypeError, ValueError):
            parsed[key] = value
    return parsed


def cmd_settings_show(args) -> int:
    from core import settings_ops

    _emit(settings_ops.read_settings())
    return 0


def cmd_settings_set(args) -> int:
    from core import settings_ops

    if args.file:
        with open(args.file, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if isinstance(payload, dict) and "settings" in payload:
            payload = payload["settings"]
        if not isinstance(payload, dict):
            raise CoreError("invalid_argument", "--file 的內容必須是 JSON 物件（或含 settings 的物件）")
        settings = payload
    else:
        settings = dict(settings_ops.read_settings().get("settings") or {})
        settings.update(_parse_settings_pairs(args.set))
    result = settings_ops.apply_settings(settings)
    _emit({"ok": True, "settings": result.get("settings")})
    return 0


def cmd_settings_downloader(args) -> int:
    from core import settings_ops

    _emit(settings_ops.downloader_state())
    return 0


def cmd_settings_themes(args) -> int:
    from core import settings_ops

    _emit(settings_ops.list_themes())
    return 0


def cmd_settings_theme(args) -> int:
    from core import settings_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        result = settings_ops.apply_theme(entry["paths"], args.name, regen=args.regen)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", **result})
    return 0


def cmd_settings_versions_show(args) -> int:
    from core import settings_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        result = settings_ops.version_state(entry["paths"])
    _emit({"save": f"{entry['username']}/{entry['save_id']}", **result})
    return 0


def cmd_settings_versions_set(args) -> int:
    from core import settings_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        state = {"version_ref": args.ref, "version_cmp1": args.cmp1, "version_cmp2": args.cmp2}
        result = settings_ops.apply_versions(entry["paths"], state)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", **result})
    return 0


def cmd_settings_videos_list(args) -> int:
    from core import settings_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        rows = settings_ops.list_videos(entry["paths"])
    if args.missing_only:
        rows = [row for row in rows
                if not (row.get("source") or (row.get("video_info_match") or {}))]
    _emit(rows)
    return 0


def cmd_settings_videos_set(args) -> int:
    from core import settings_ops

    try:
        video_info = json.loads(args.video)
    except (TypeError, ValueError) as exc:
        raise CoreError("invalid_argument", f"--video 必須是 JSON 物件：{exc}") from exc
    if not isinstance(video_info, dict):
        raise CoreError("invalid_argument", "--video 必須是 JSON 物件")
    with _DataRoot():
        entry = _resolve_save(args.save)
        result = settings_ops.set_video_source(entry["paths"], args.clip, video_info)
    _emit(result)
    return 0


def cmd_settings_regen(args) -> int:
    from core import settings_ops

    with _DataRoot():
        entry = _resolve_save(args.save)
        result = settings_ops.regen_resources(entry["paths"], force=not args.no_force)
    _emit({"save": f"{entry['username']}/{entry['save_id']}", **result})
    return 0


# ---------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Chuni B50 Studio 功能入口（不依賴任何 UI 框架）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="環境／資料根／存檔自檢")
    p.set_defaults(func=cmd_doctor)

    saves = sub.add_parser("saves", help="存檔")
    saves_sub = saves.add_subparsers(dest="saves_command", required=True)
    p = saves_sub.add_parser("list", help="列出全部存檔")
    p.set_defaults(func=cmd_saves_list)

    save = sub.add_parser("save", help="① 存檔：從成績資料建一份新存檔")
    ssub2 = save.add_subparsers(dest="save_command", required=True)
    p = ssub2.add_parser("sources", help="支援的來源格式")
    p.set_defaults(func=cmd_save_sources)
    p = ssub2.add_parser("parse", help="只解析成績文字，不建檔")
    p.add_argument("--source", choices=("csv", "monkey"), required=True)
    p.add_argument("--file", required=True, help="輸入檔；- 代表 stdin")
    p.add_argument("--out", default=None, help="把解析結果寫成 JSON 檔")
    p.set_defaults(func=cmd_save_parse)
    p = ssub2.add_parser("create", help="建立存檔（可同時產剪輯配置）")
    p.add_argument("--user", required=True, help="使用者名（存檔目錄名）")
    p.add_argument("--source", choices=("csv", "monkey"), required=True)
    p.add_argument("--file", required=True, help="輸入檔；- 代表 stdin")
    p.add_argument("--save-id", default=None, help="指定存檔時間戳（預設現在）")
    p.add_argument("--region", default="CN", choices=("CN", "INT", "JP"))
    p.add_argument("--server", default="lxns", choices=("fish", "lxns", "intr", "csv"))
    p.add_argument("--theme", default="default")
    p.add_argument("--root", default=None, help="存檔根目錄（預設 DATA_ROOT/b30_datas）")
    p.add_argument("--no-config", action="store_true", help="只建存檔，不產 video_configs.json")
    p.set_defaults(func=cmd_save_create)
    p = ssub2.add_parser("config", help="對既有存檔重產剪輯配置")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--start-min", type=int, default=None)
    p.add_argument("--start-max", type=int, default=None)
    p.add_argument("--play-time", type=int, default=None)
    p.set_defaults(func=cmd_save_config)

    export = sub.add_parser("export", help="④ 匯出：烘焙／渲染／拼接")
    esub = export.add_subparsers(dest="export_command", required=True)
    for name, help_text in (("plan", "渲染待辦與目前階段（唯讀）"),
                            ("bake", "烘焙底圖／卡片"),
                            ("render", "逐段渲染"),
                            ("combine", "拼接成片"),
                            ("all", "烘焙→渲染→拼接")):
        p = esub.add_parser(name, help=help_text)
        p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
        if name in ("plan", "bake", "render", "all"):
            p.add_argument("--force", action="store_true", help="忽略快取重做")
        if name in ("render", "all"):
            p.add_argument("--limit", type=int, default=None, help="只做前 N 段")
            p.add_argument("--threads", type=int, default=4)
        if name == "plan":
            p.set_defaults(func=cmd_export_plan)
        else:
            p.set_defaults(func=cmd_export_run)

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

    settings = sub.add_parser("settings", help="⑤ 設定：抓取／版本／主題／素材")
    ssub = settings.add_subparsers(dest="settings_command", required=True)

    p = ssub.add_parser("show", help="顯示目前抓取設定（16 鍵＋唯讀欄位）")
    p.set_defaults(func=cmd_settings_show)

    p = ssub.add_parser("set", help="寫回抓取設定")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="逐項覆寫，可重複")
    p.add_argument("--file", default=None, help="用 JSON 檔整份覆寫")
    p.set_defaults(func=cmd_settings_set)

    p = ssub.add_parser("downloader", help="下載器與憑證狀態（不登入）")
    p.set_defaults(func=cmd_settings_downloader)

    p = ssub.add_parser("themes", help="列出可用主題")
    p.set_defaults(func=cmd_settings_themes)

    p = ssub.add_parser("theme", help="套用主題到某份存檔")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--name", required=True, help="主題名（custom_ 前綴＝解鎖編輯）")
    p.add_argument("--regen", action="store_true", help="套用後重新生成素材")
    p.set_defaults(func=cmd_settings_theme)

    versions = ssub.add_parser("versions", help="版本選擇")
    vs = versions.add_subparsers(dest="versions_command", required=True)
    p = vs.add_parser("show", help="目前版本選擇與可選項")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.set_defaults(func=cmd_settings_versions_show)
    p = vs.add_parser("set", help="套用版本選擇")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--ref", required=True, help="基準服：CN／INT／JP")
    p.add_argument("--cmp1", default=None, help="對比服 1")
    p.add_argument("--cmp2", default=None, help="對比服 2")
    p.set_defaults(func=cmd_settings_versions_set)

    videos = ssub.add_parser("videos", help="逐首影片來源")
    vsub = videos.add_subparsers(dest="videos_command", required=True)
    p = vsub.add_parser("list", help="列出逐首影片來源與狀態")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--missing-only", action="store_true", help="只列沒有來源的")
    p.set_defaults(func=cmd_settings_videos_list)
    p = vsub.add_parser("set", help="改某首的影片來源")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--clip", required=True, help="clip_id（例如 Best_1）")
    p.add_argument("--video", required=True, help="video_info_match 的 JSON")
    p.set_defaults(func=cmd_settings_videos_set)

    p = ssub.add_parser("regen", help="重新生成卡片／素材")
    p.add_argument("--save", required=True, help="存檔：user/saveid 或 latest")
    p.add_argument("--no-force", action="store_true", help="只補缺的，不全部重畫")
    p.set_defaults(func=cmd_settings_regen)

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
