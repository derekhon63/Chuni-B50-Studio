"""手動稽核：對三份真實存檔逐項印出 SaveState 判定所依據的檔案事實。

**只讀**（不呼叫 --write、不寫任何存檔檔）。不是 unittest 的一部分：
檔名不符 `test_*.py`，`python -m unittest discover tests` 不會執行它。

用法（在應用根 D:\\chu-gen）：
    $env:PYTHONIOENCODING='utf-8'
    venv\\Scripts\\python.exe tests\\audit_real_saves.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from utils import SaveState as SS  # noqa: E402
from utils.PathUtils import get_data_paths  # noqa: E402

SAVE_IDS = ("20261207_144740", "20261207_185742", "20261207_185747")
USER = "player"

SOURCE_NAMES = ("b30_config.json", "b30_raw.json", "customization.json", "versions_manifest.json")


def _ts(t):
    return "—" if t is None else datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _age(t):
    return "—" if t is None else f"{t:.3f}"


def main():
    for save_id in SAVE_IDS:
        paths = get_data_paths(USER, save_id)
        state = SS.derive(paths, username=USER)
        print("=" * 100)
        print(f"存檔 {USER}/{save_id}")
        print(f"  階段={state['stage']}  total={state['total']}")
        print(f"  counts={state['counts']}")
        print(f"  flags={state['flags']}")
        print(f"  details={state['details']}")
        print(f"  edit={state['edit']}  export={state['export']}")

        print("  -- 來源檔 mtime")
        for name, ts in state["sources"].items():
            if name == "theme":
                print(f"    {name:28s} = {ts!r}")
            else:
                print(f"    {name:28s} = {_ts(ts)} ({_age(ts)})")

        print("  -- 卡片：過期/缺失清單與「哪一個來源比它新」")
        for status_name in ("stale", "missing"):
            keys = [k for k, v in state["cards"].items() if v["status"] == status_name]
            if not keys:
                continue
            print(f"    {status_name}: {len(keys)} 首 {keys}")
            for key in keys:
                item = state["cards"][key]
                if status_name != "stale":
                    print(f"      {key:10s} path={item['path']}")
                    continue
                newer = [
                    (name, ts)
                    for name, ts in state["sources"].items()
                    if name in SOURCE_NAMES and ts is not None
                    and (item["mtime"] or 0) + 1 < ts
                ]
                print(f"      {key:10s} png={_ts(item['mtime'])} "
                      f"→ 較新的來源: {[(n, _ts(t), round(t - (item['mtime'] or 0), 3)) for n, t in newer]}")

        print("  -- 素材：ok 的 clip_file 抽樣")
        ok_keys = [k for k, v in state["videos"].items() if v["status"] == "ok"][:3]
        for key in ok_keys:
            print(f"    {key:10s} source={state['videos'][key]['source']} "
                  f"clip_file={state['videos'][key]['clip_file']}")
        print(f"    no_source={len(state['lists']['no_source'])} "
              f"videos_missing={len(state['lists']['videos_missing'])}")

        # 「素材 ok」是否真有檔案證據：直接看全站下載目錄
        try:
            from utils.DataUtils import load_video_cache_index
            cache_index = load_video_cache_index()
        except Exception:
            cache_index = {}
        missing_files = []
        for key, item in state["videos"].items():
            if item["status"] != "ok":
                continue
            clip = item.get("clip_file") or ""
            p = os.path.join(SS.DOWNLOADS_DIR, clip)
            if not SS.is_artifact_valid(p):
                missing_files.append((key, clip))
        print(f"    下載目錄 videos/downloads 內，判 ok 卻找不到有效檔: {missing_files}")
        print(f"    cache_index 筆數={len(cache_index)}")

        print("  -- 卡片 PNG mtime 全表（依 mtime 排序；相對 versions_manifest 的差）")
        vm = state["sources"].get("versions_manifest.json")
        pngs = []
        for key, item in state["cards"].items():
            if item.get("mtime") is not None:
                pngs.append((item["mtime"], key))
        pngs.sort()
        for ts, key in pngs:
            delta = "—" if vm is None else f"{ts - vm:+.3f}s"
            print(f"    {_ts(ts)}  {key:10s}  相對 versions_manifest={delta}  "
                  f"status={state['cards'][key]['status']}")

        print("  -- 抓片索引檔案")
        for label, key in (("config_yt", "config_yt"), ("config_bi", "config_bi")):
            p = paths[key]
            print(f"    {label:10s} exists={os.path.exists(p)} mtime={_ts(SS._mtime(p))}")

        print("  -- 剪輯配置 / 成片")
        vc = paths["video_config"]
        if os.path.exists(vc):
            cfg = SS._safe_json(vc, {})
            if isinstance(cfg, dict):
                print(f"    video_configs.json mtime={_ts(SS._mtime(vc))} "
                      f"main={len(cfg.get('main') or [])} intro={len(cfg.get('intro') or [])} "
                      f"ending={len(cfg.get('ending') or [])}")
        out_dir = paths["output_video_dir"] or ""
        print(f"    output_video_dir exists={os.path.isdir(out_dir)}")
        if os.path.isdir(out_dir):
            mp4s = sorted(
                (SS._mtime(os.path.join(out_dir, n)), n)
                for n in os.listdir(out_dir) if n.lower().endswith(".mp4") and SS.is_artifact_valid(
                    os.path.join(out_dir, n))
            )
            for ts, name in mp4s[-3:]:
                print(f"      {name:24s} mtime={_ts(ts)}")
        print(f"    成片減剪輯配置 = "
              f"{round((state['export'].get('mtime') or 0) - (state['edit'].get('mtime') or 0), 3)}s")

        # manifest 現況（只讀，不建立）
        mp = SS.manifest_path(paths)
        print(f"  -- save_manifest.json exists={os.path.exists(mp)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
