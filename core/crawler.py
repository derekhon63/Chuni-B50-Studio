"""B 站／YouTube 譜面確認影片抓取（C2 由凍結舊倉庫 `utils/video_crawler.py` 搬入）。

搬遷決定（2026-12-09，清理波 C2）：
- 舊 UI 的掃碼登入函式不搬（原 UI 的登入對話框）；登入對話框改由 app_ui 走
  `core.oauth_utils` 重寫（P5）。本檔只留 `BilibiliQrCodeLoginSession` 這種純邏輯會話物件。
- 依賴改接現有 core：`core.paths`（全域設定／路徑解析）、`core.page_utils`（字串清洗）、
  `core.ffmpeg`（ffmpeg 定位）；模組層不再 import `utils`。
- 不依賴 cwd：憑證路徑用 `core.paths.resolve_app_path` 錨在應用根（`cred_datas/` 已列入
  .gitignore，是 v2 自己的可寫位置；資料根 DATA_ROOT 可能指向唯讀的凍結舊倉庫）。
"""
# import tkinter as tk
from urllib.parse import quote
# from PIL import Image, ImageTk
from abc import ABC, abstractmethod
from core.ffmpeg import get_ffmpeg_binary
from core.page_utils import remove_html_tags_and_invalid_chars
from core.paths import APP_ROOT, read_global_config, resolve_app_path
from bilibili_api import login_v2, user, search, video, Credential, sync, HEADERS
import os, re, json, asyncio, pickle, threading, traceback, subprocess, shutil, requests, time, uuid, unicodedata

# httpx 单独 import：它在合并那行里会先抛裸 ModuleNotFoundError，用户看不到该装什么。
# 本项目的视频分片下载本来就依赖 httpx，缺它等于下载功能不可用，所以这里 fail fast 并给指令。
try:
    import httpx
except ImportError as exc:
    raise ImportError(
        "缺少 httpx，B 站请求与视频分片下载无法工作。请执行：\n"
        "    pip install \"httpx>=0.24\"\n"
        "从源码运行请先激活 Chuni B50 Studio 虚拟环境；用 Release 包则联系作者补入依赖。"
    ) from exc

# B 站请求改走 httpx 传输层，不依赖便携包里 aiohttp 那一串三方版本耦合：
# aiohttp 3.13 无条件读 yarl.URL.host_port_subcomponent（yarl<1.17 没有该属性 ⇒ 每次请求
# AttributeError），又按 Brotli>=1.2 的双参 process(data, max_length) 调 python-brotli
# （1.1.0 的 process 只收一个参数 ⇒ TypeError 被 aiohttp 的裸 except 改写成
# "Can not decode content-encoding: br"，看起来像 B 站挂了/风控）。两种半装组合在发行包里
# 都可能碰到，且用户侧无法要求他们 pip install。httpx 自带 URL 类型、按单参 process 解码，
# 两处一并绕开。
try:
    from bilibili_api.utils.network import select_client, request_settings
except ImportError as exc:
    raise ImportError(
        "bilibili-api 版本过旧，没有 utils.network.select_client，无法切换传输层。"
        "请升级到 bilibili-api-python~=17.4.2。"
    ) from exc

try:
    select_client('httpx')
except Exception as exc:
    # 不静默退回 aiohttp：那等于把上面那串版本耦合又请回来。宁可显式失败让用户来找作者。
    raise RuntimeError(
        f"切换到 httpx 传输层失败：{type(exc).__name__}: {exc}。"
        "这通常是 bilibili-api 或 httpx 版本不匹配；请不要改回 aiohttp 硬跑，"
        "把这条报错连同 bilibili-api-python / httpx 版本发给作者。"
    ) from exc


# ffmpeg 的路径解析与实际调用都收在 merge_streams() 里（统一走 core.ffmpeg.get_ffmpeg_binary）；
# 不再用 os.system 拼 shell 字符串，也就不再需要按平台写重定向。
MAX_LOGIN_RETRIES = 3
# 单次搜索请求的候选扫描池；最终保留几条由 search_max_results 在排名之后决定
SEARCH_SCAN_SIZE = 50
BILI_URL_PREFIX = "https://www.bilibili.com/video/"
YTB_URL_PREFIX = "https://www.youtube.com/watch?v="

# B 站凭证固定落在应用根（不是 cwd，也不是 DATA_ROOT）：`cred_datas/` 是 .gitignore 里
# 的本机可写目录；数据根可能指向只读的冻结旧仓库，登入写回不能往那里写。
CREDENTIAL_REL_PATH = os.path.join("cred_datas", "bilibili_cred.pkl")
CREDENTIAL_PATH = resolve_app_path(CREDENTIAL_REL_PATH)


def normalize_proxy(address):
    """把用户填的代理地址补成 httpx / requests 认得的形态，空值返回 None。

    `global_config.yaml` 与界面占位符写的都是 `127.0.0.1:7890` 这种不带 scheme 的形式，
    而 httpx 会直接 ValueError("Unknown scheme for proxy URL")，requests 则是原样透传、
    到建连接时才抛 InvalidProxyURL —— 于是"勾了代理反而全失败"和"填对了也没用"看起来
    是同一种故障。已带 scheme 的（含 socks5://）原样保留。
    """
    if address is None:
        return None
    text = str(address).strip()
    if not text:
        return None
    if '://' in text:
        return text
    return f"http://{text}"

# 获取关键字
def get_keyword(downloader_type, title_name, level_index):
    if not level_index:
        print(f"警告: 谱面【{title_name}】具有未指定的难度！")
    # YouTube 的搜尋對括號很敏感：`曲名 (譜面確認) [CHUNITHM チュウニズム]`
    # 這種寫法實測只回 1 條無關影片（glory MAX 會撞 DJMAX），拆成純文字詞才好使
    return (
        f"{title_name} {level_index} 譜面確認 CHUNITHM"
        if downloader_type in ("youtube", "yt-dlp")
        else f"【CHUNITHM/中二节奏】谱面确认 {title_name} {level_index}"
    )

def get_keyword_fallback(downloader_type, title_name, level_index):
    """曲名前置的备选关键词

    B 站会把【CHUNITHM/中二节奏】这类带括号和斜杠的长关键词按词拆分再按热度排序，
    实测同一首曲子主关键词扫 50 条零命中，而曲名放最前能命中正确的谱面确认视频。
    备选只留曲名 + 谱面确认 + 难度这三个有区分度的词：中二节奏/CHUNITHM 几乎出现在
    所有相关视频里，对区分毫无贡献，只会稀释曲名的权重，把原曲、手元之类的高热
    结果顶到前排（表现为搜出一堆奇奇怪怪的视频）。
    """
    if downloader_type in ("youtube", "yt-dlp"):
        # 官方全名常常是「短名 -副標- from 作品」，整串丟去搜只會撈到原曲/合輯；
        # 實測取第一段（ビッグブリッヂの死闘）就能直接命中譜面確認
        import re
        core = re.split(r"\s+-\s*|-\s|～|~|（|\(|【|／|/", title_name)[0].strip()
        core = core or title_name
        return f"{core} {level_index} 譜面確認"
    return f"{title_name} 谱面确认 {level_index}"

def convert_duration_to_seconds(duration: str) -> int:
    try:
        minutes, seconds = map(int, duration.split(':'))
        return minutes * 60 + seconds
    except (ValueError, TypeError, AttributeError):
        # 裸 except 会连 KeyboardInterrupt 一起吞掉；这里真正要兜的只有
        # "mm:ss 解析不了"（非数字、多段冒号、传进来的不是字符串）
        return int(duration)

# def load_credential(credential_path):
#     if not os.path.isfile(credential_path):
#         print("#####【bilibili】未找到登录凭证，请重新扫码登录（若首次扫描登录未成功，请关闭当前二维码窗口，程序会要求重新登录）")
#         return None
#     else:
#         # 读取凭证文件
#         with open(credential_path, 'rb') as f:
#             loaded_data = pickle.load(f)
        
#         try:
#             # 创建 Credential 实例
#             credential = Credential(
#                 sessdata=loaded_data.sessdata,
#                 bili_jct=loaded_data.bili_jct,
#                 buvid3=loaded_data.buvid3,
#                 dedeuserid=loaded_data.dedeuserid,
#                 ac_time_value=loaded_data.ac_time_value
#             )
#         except:
#             traceback.print_exc()
#             print("#####【bilibili】登录凭证无效，请重新扫码登录（若首次扫描登录未成功，请关闭当前二维码窗口，程序会要求重新登录）")
#             return False
        
#         # 验证凭证的有效性
#         is_valid = sync(credential.check_valid())
#         if not is_valid:
#             print("#####【bilibili】登录凭证无效，请重新扫码登录（若首次扫描登录未成功，请关闭当前二维码窗口，程序会要求重新登录）")
#             return None
#         try:
#             need_refresh = sync(credential.check_refresh())
#             if need_refresh:
#                 print("#####【bilibili】正在尝试刷新登录凭证。")
#                 sync(credential.refresh())
#         except:
#             traceback.print_exc()
#             print("#####【bilibili】刷新登录凭证失败，请重新扫码登录（若首次扫描登录未成功，请关闭当前二维码窗口，程序会要求重新登录）")
#             return None
        
#         print(f"#####【bilibili】缓存登录成功：{sync(user.get_self_info(credential))['name']}")
#         return credential

def save_credential(credential, credential_path):
    """原子写回凭证：临时文件 + os.replace，和 core.paths.save_config 一个口径。

    凭证 pickle 坏一半的话，下次 load_credential 的 pickle.load 会抛，然后按"损坏"分支
    把文件删掉，用户被强制重新扫码 —— 所以绝不能就地截断重写。
    """
    folder = os.path.dirname(credential_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp_file = f"{credential_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_file, 'wb') as f:
            pickle.dump(credential, f)
        for _ in range(20):
            try:
                os.replace(tmp_file, credential_path)
                return
            except PermissionError:
                time.sleep(0.03)
        raise PermissionError(f"{credential_path} 一直被占用，凭证未写回")
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)

def load_credential(credential_path):
    if not os.path.isfile(credential_path):
        print("#####【未找到bilibili登录凭证，请先扫码登录】")
        return None, None
    else:
        # 读取凭证文件
        corrupt_error = None
        with open(credential_path, 'rb') as f:
            try:
                loaded_data = pickle.load(f)
            except Exception as e:  # noqa: BLE001 - 壞檔要把原因帶去提示訊息
                corrupt_error = e
        if corrupt_error is not None:
            # 凭证二进制文件损坏或格式错误，删除凭证并提示重新登录。
            # 刪除必須在 `with open` 之外：Windows 上檔案句柄還開著時 os.remove 會 PermissionError，
            # 舊寫法在區塊內刪檔，結果損壞的憑證永遠刪不掉、每次啟動都再炸一次（實測 WinError 5）。
            try:
                if os.path.isfile(credential_path):
                    os.remove(credential_path)
            except OSError as remove_exc:
                print(f"#####【bilibili】損壞的登録憑證刪除失敗（可手動刪除）：{remove_exc}")
            print(f"#####【bilibili】读取登录凭证失败: {str(corrupt_error)}，请重新扫码登录")
            return None, None
        
        try:
            # 创建 Credential 实例
            credential = Credential(
                sessdata=loaded_data.sessdata,
                bili_jct=loaded_data.bili_jct,
                buvid3=loaded_data.buvid3,
                dedeuserid=loaded_data.dedeuserid,
                ac_time_value=loaded_data.ac_time_value
            )
        except Exception:
            # 裸 except 会把 Ctrl+C 也算成"凭证无效"并返回 None，控制台的取消操作因此没反馈
            traceback.print_exc()
            print("#####【bilibili】登录凭证无效，请重新扫码登录")
            return None, None
        
        # 验证凭证的有效性
        is_valid = sync(credential.check_valid())
        if not is_valid:
            print("#####【bilibili】登录凭证已失效，请重新扫码登录")
            return None, None
        try:
            need_refresh = sync(credential.check_refresh())
            if need_refresh:
                print("#####【bilibili】正在尝试刷新登录凭据。")
                sync(credential.refresh())
                # B 站刷新是换发新 cookie：不落盘的话内存里是新的、磁盘上还是旧的。
                # 旧值就此作废，下次启动判失效 → 用户被强制重新扫码（作者本机实测撞过）。
                # 写回单独兜异常：刷新已经成功，本次会话这份凭据是能用的；Windows 上
                # os.replace 被别的句柄挡住时不该把"存不下"报成"登录失效"。
                try:
                    save_credential(credential, credential_path)
                    print("#####【bilibili】刷新后的凭据已写回本地")
                except Exception as e:
                    print(f"#####【bilibili】刷新成功但写回失败: {e}；本次可用，"
                          f"下次启动可能要重新扫码")
        except Exception as e:
            traceback.print_exc()
            print(f"#####【bilibili】刷新登录凭证失败: {e}，请重新扫码登录")
            return None, None
        
        username = sync(user.get_self_info(credential))['name']
        print(f"#####【bilibili】缓存登录成功：{username}")
        return credential, username

# async def download_url_from_bili(url: str, out: str, info: str):
#     async with httpx.AsyncClient(headers=HEADERS) as sess:
#         resp = await sess.get(url)
#         length = resp.headers.get('content-length')
#         with open(out, 'wb') as f:
#             process = 0
#             for chunk in resp.iter_bytes(1024):
#                 if not chunk:
#                     break

#                 process += len(chunk)
#                 percentage = (process / int(length)) * 100 if length else 0
#                 print(f'      -- [正在从bilibili下载流: {info} {percentage:.2f}%]', end='\r')
#                 f.write(chunk)
#         print("完成。\n")

_BILI_FALLBACK_4XX = {403, 404, 410, 429}


def _should_fallback_bili_status(status) -> bool:
    """403/404/410/429 以及所有 5xx（含 B 站 CDN 常見的 567）一律自動切備用鏡像。"""
    return isinstance(status, int) and (status in _BILI_FALLBACK_4XX or status >= 500)


def _is_deprioritized_bili_mirror(url: str) -> bool:
    text = str(url or "").lower()
    return "mirrorakam" in text or "akamaized.net" in text or ".mcdn." in text


def _stream_candidate_urls(stream) -> list[str]:
    """整理單條 B 站媒體流的候選下載 URL（主連結 + backup_url 去重，Akamai／PCDN 降權放後）。"""
    raw = []
    primary = getattr(stream, "url", None)
    if primary:
        raw.append(str(primary).strip())
    backups = getattr(stream, "backup_url", None) or []
    if isinstance(backups, str):
        backups = [backups]
    for item in backups:
        text = str(item or "").strip()
        if text:
            raw.append(text)
    deduped = list(dict.fromkeys(u for u in raw if u))
    preferred = [u for u in deduped if not _is_deprioritized_bili_mirror(u)]
    fallback = [u for u in deduped if _is_deprioritized_bili_mirror(u)]
    return preferred + fallback


def _normalize_bili_urls(url, backup_urls=None) -> list[str]:
    raw = list(url) if isinstance(url, (list, tuple)) else [url]
    if backup_urls:
        raw.extend(list(backup_urls) if isinstance(backup_urls, (list, tuple)) else [backup_urls])
    return list(dict.fromkeys(str(u).strip() for u in raw if u and str(u).strip()))


_BILI_PROGRESS_LOCK = threading.Lock()
_BILI_LAST_LINE_WIDTH = 0


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _format_speed(bytes_per_sec: float) -> str:
    if bytes_per_sec >= 1024 * 1024:
        return f"{bytes_per_sec / (1024 * 1024):.2f} MB/s"
    if bytes_per_sec >= 1024:
        return f"{bytes_per_sec / 1024:.1f} KB/s"
    return f"{max(0.0, bytes_per_sec):.0f} B/s"


def _format_eta(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    if secs >= 3600:
        hours, rem = divmod(secs, 3600)
        mins, secs = divmod(rem, 60)
        return f"{hours}h{mins:02d}m"
    if secs >= 60:
        mins, secs = divmod(secs, 60)
        return f"{mins}m{secs:02d}s"
    return f"{secs}s"


def _format_bili_progress_bar(info: str, downloaded: int, total_length: int | None,
                              elapsed: float, session_bytes: int | None = None,
                              width: int = 24) -> str:
    measured = downloaded if session_bytes is None else session_bytes
    speed = (measured / elapsed) if elapsed > 0 else 0.0
    speed_text = _format_speed(speed)
    dl_mb = downloaded / (1024 * 1024)
    if total_length and total_length > 0:
        ratio = min(1.0, max(0.0, downloaded / total_length))
        filled = int(round(ratio * width))
        bar = "█" * filled + "░" * (width - filled)
        total_mb = total_length / (1024 * 1024)
        if downloaded >= total_length:
            eta_text = "0s"
        elif speed > 0:
            eta_text = _format_eta((total_length - downloaded) / speed)
        else:
            eta_text = "--"
        return (
            f"      -- [bilibili {info}] [{bar}] {ratio * 100:5.1f}% "
            f"| {dl_mb:5.2f}/{total_mb:.2f} MB | {speed_text} | ETA {eta_text}"
        )
    return f"      -- [bilibili {info}] 已下载 {dl_mb:.2f} MB | {speed_text}"


def _write_bili_progress(line: str, *, final: bool = False) -> None:
    global _BILI_LAST_LINE_WIDTH
    with _BILI_PROGRESS_LOCK:
        vis_width = _display_width(line)
        pad = " " * max(0, _BILI_LAST_LINE_WIDTH - vis_width)
        if final:
            print(f"\r{line}{pad}", flush=True)
            _BILI_LAST_LINE_WIDTH = 0
        else:
            print(f"\r{line}{pad}", end="", flush=True)
            _BILI_LAST_LINE_WIDTH = vis_width


async def download_url_from_bili(url, out: str, info: str, max_retries=3, proxy=None,
                                 backup_urls=None):
    """
    从B站流式下载媒体文件，支持实时 CLI 进度条、断点续传、自动重试与备用 CDN 镜像切换（如 403 Forbidden）
    
    Args:
        url: 主下载 URL（或候选 URL 列表）
        out: 输出文件路径
        info: 文件类型信息（用于显示）
        max_retries: 单个节点最大重试次数
        proxy: 可选代理地址
        backup_urls: 备用 CDN URL 列表
    """
    candidates = _normalize_bili_urls(url, backup_urls)
    if not candidates:
        raise ValueError(f"{info} 缺少有效的下载 URL")

    timeout = httpx.Timeout(
        connect=30.0,    # 连接超时
        read=60.0,       # 读取超时（大文件需要较长读取时间）
        write=30.0,      
        pool=None
    )

    last_error = None
    for idx, current_url in enumerate(candidates):
        has_next = idx + 1 < len(candidates)
        downloaded_size = 0
        retry_count = 0

        while retry_count < max_retries:
            try:
                headers = HEADERS.copy()
                # B 站海外／COS／Akamai CDN 的 DASH .m4s 分片會直接拒絕不帶 Range 的整檔 GET（回 567/403），
                # 模仿官方 DASH 播放器始終帶上 Range（首請求 bytes=0-、續傳 bytes=<已下大小>-）即可正常回 206。
                headers['Range'] = f'bytes={downloaded_size}-'
                if os.path.exists(out) and downloaded_size > 0:
                    _write_bili_progress(f"      -- [尝试续传 {info}，从 {downloaded_size} 字节处继续]", final=True)

                async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True,
                                             proxy=proxy) as sess:
                    async with sess.stream("GET", current_url) as resp:
                        if resp.status_code == 416:  # Range Not Satisfiable
                            if os.path.exists(out) and os.path.getsize(out) >= int(resp.headers.get('content-length', 0)):
                                _write_bili_progress(f"      -- [{info} 已经下载完成]", final=True)
                                return

                        resp.raise_for_status()

                        total_length = resp.headers.get('content-length')
                        if total_length:
                            total_length = int(total_length)
                            if 'Range' in headers:
                                total_length += downloaded_size

                        mode = 'ab' if downloaded_size > 0 else 'wb'
                        start_time = time.monotonic()
                        last_render = 0.0
                        session_bytes = 0
                        with open(out, mode) as f:
                            process = downloaded_size

                            async for chunk in resp.aiter_bytes(64 * 1024):  # 64KB chunks 实时刷新进度条
                                if not chunk:
                                    break

                                f.write(chunk)
                                chunk_len = len(chunk)
                                process += chunk_len
                                session_bytes += chunk_len

                                now = time.monotonic()
                                if now - last_render >= 0.15 or (total_length and process >= total_length):
                                    elapsed = now - start_time
                                    _write_bili_progress(_format_bili_progress_bar(
                                        info, process, total_length, elapsed, session_bytes=session_bytes,
                                    ))
                                    last_render = now

                            downloaded_size = process

                            if total_length and downloaded_size < total_length:
                                raise Exception(f"下载不完整: {downloaded_size}/{total_length}")

                            elapsed = max(time.monotonic() - start_time, 1e-6)
                            _write_bili_progress(_format_bili_progress_bar(
                                info, downloaded_size, total_length or downloaded_size,
                                elapsed, session_bytes=session_bytes,
                            ), final=True)
                            avg_speed = _format_speed(session_bytes / elapsed)
                            _write_bili_progress(
                                f"      -- [{info} 下载完成，共 {downloaded_size/1024/1024:.2f}MB，耗时 {elapsed:.1f}s，均速 {avg_speed}]",
                                final=True,
                            )
                            return

            except httpx.HTTPStatusError as e:
                last_error = e
                status = e.response.status_code if e.response is not None else None
                if _should_fallback_bili_status(status) and has_next:
                    _write_bili_progress(
                        f"      -- [{info} 节点返回 HTTP {status}，切换备用镜像 ({idx + 2}/{len(candidates)})]",
                        final=True,
                    )
                    if os.path.exists(out):
                        try:
                            os.remove(out)
                        except OSError:
                            pass
                    break
                _write_bili_progress(f"      -- [下载出错: {str(e)}]", final=True)
                raise
            except (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.ReadError, 
                    httpx.RemoteProtocolError, httpx.NetworkError) as e:
                last_error = e
                retry_count += 1
                if retry_count < max_retries:
                    wait_time = 2 ** retry_count  # 指数退避：2,4,8秒
                    _write_bili_progress(f"      -- [{info} 下载中断: {str(e)[:50]}...]", final=True)
                    _write_bili_progress(f"      -- [{info} 等待 {wait_time} 秒后重试 ({retry_count}/{max_retries})...]", final=True)

                    if os.path.exists(out):
                        downloaded_size = os.path.getsize(out)

                    await asyncio.sleep(wait_time)
                elif has_next:
                    _write_bili_progress(
                        f"      -- [{info} 当前节点重试用尽，切换备用镜像 ({idx + 2}/{len(candidates)})]",
                        final=True,
                    )
                    if os.path.exists(out):
                        try:
                            os.remove(out)
                        except OSError:
                            pass
                    break
                else:
                    _write_bili_progress(f"      -- [{info} 下载失败，已重试 {max_retries} 次]", final=True)
                    raise
            except Exception as e:
                _write_bili_progress(f"      -- [{info} 下载出错: {str(e)}]", final=True)
                raise

    if last_error is not None:
        raise last_error


def _pick_bili_streams_compat(detecter, high_res):
    """自行挑选媒体流：[最佳视频流, 最佳音频流]，挑不到时为 [None, None]"""
    max_video_quality = video.VideoQuality._1080P_60 if high_res else video.VideoQuality._480P
    max_audio_quality = video.AudioQuality._192K
    video_streams, audio_streams = [], []

    for stream in detecter.detect_all():
        if isinstance(stream, video.VideoStreamDownloadURL):
            if stream.video_quality == video.VideoQuality.DOLBY:
                continue
            if not high_res and stream.video_quality == video.VideoQuality.HDR:
                continue
            if stream.video_quality.value > max_video_quality.value:
                continue
            video_streams.append(stream)
        elif isinstance(stream, video.AudioStreamDownloadURL):
            if stream.audio_quality == video.AudioQuality.DOLBY:
                continue
            if not high_res and stream.audio_quality == video.AudioQuality.HI_RES:
                continue
            if stream.audio_quality.value > max_audio_quality.value:
                continue
            audio_streams.append(stream)

    # 与 bilibili-api 一致：高清晰度模式下杜比视界 / HDR 优先
    def video_priority(stream):
        is_dolby_or_hdr = stream.video_quality in (video.VideoQuality.DOLBY, video.VideoQuality.HDR)
        return (int(is_dolby_or_hdr), stream.video_quality.value)

    best_video = max(video_streams, key=video_priority, default=None)
    best_audio = max(audio_streams, key=lambda s: s.audio_quality.value, default=None)
    return [best_video, best_audio]

class UserFacingDownloadError(RuntimeError):
    """原因已经写给使用者看了：外层不要再套一层 "YouTube 下载失败: RuntimeError: …"，
    否则界面上那句话会既啰嗦又重复视频 ID（用户要把它粘回来反馈）。"""


def _ffmpeg_bin(tool_name: str = 'ffmpeg') -> str:
    """定位 ffmpeg：統一走 `core.ffmpeg.get_ffmpeg_binary`（運行目錄 → 應用根目錄 → PATH）。

    自己再留一層兜底不是為了重寫邏輯，而是讓只被部分更新的安裝也能跑：
    萬一 core.ffmpeg 找不到（丟 FileNotFoundError），這裡仍能找到隨包放在應用根目錄的
    那份 ffmpeg，不必要求用戶拷文件或改 PATH。
    """
    try:
        return get_ffmpeg_binary(tool_name)
    except Exception:
        executable = f"{tool_name}.exe" if os.name == 'nt' else tool_name
        bundled = os.path.join(APP_ROOT, executable)
        if os.path.exists(bundled):
            return bundled
        return shutil.which(tool_name) or tool_name


def merge_streams(input_files, output_file):
    """把已下载好的媒体流封装成 output_file。成功返回 None，失败返回可直接展示的原因。

    旧实现是 os.system 拼字符串 + `> NUL 2>&1`：ffmpeg 的报错被丢掉、返回码没人看，
    "合并完成"因此是无条件打印，真相只剩下游存在性校验，且不带任何成因。
    """
    staged = f"{output_file}.part"
    cmd = [_ffmpeg_bin(), '-y']
    for stream_file in input_files:
        cmd += ['-i', stream_file]
    cmd += ['-vcodec', 'copy', '-acodec', 'copy', '-f', 'mp4', staged]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    except OSError as e:
        return f"无法启动 ffmpeg（{cmd[0]}）：{e}"

    if result.returncode == 0 and os.path.isfile(staged) and os.path.getsize(staged) > 0:
        os.replace(staged, output_file)
        return None

    if os.path.exists(staged):
        os.remove(staged)
    lines = [line.strip() for line in (result.stderr or '').splitlines() if line.strip()]
    return " / ".join(lines[-4:]) or f"ffmpeg 退出码 {result.returncode}，且没有产出文件"


def stash_failed_streams(temp_files, clip_name):
    """合并失败时把输入流改名留下，否则现场被清掉就没法手工复现这条 ffmpeg 命令。

    留原位（输入所在目录）而不是当前工作目录：调用方传的是绝对路径，
    拼相对名会把现场丢到用户启动程序的那个目录里。
    """
    kept = []
    for name in temp_files:
        folder = os.path.dirname(name)
        stamped = f"failed_{clip_name}_{os.path.basename(name)}"
        target = os.path.join(folder, stamped) if folder else stamped
        if os.path.exists(name):
            try:
                os.replace(name, target)
                kept.append(target)
            except OSError:
                kept.append(name)
    return kept


def _bili_temp_paths(output_name, output_path):
    """本次 B 站下載專用的三個臨時檔路徑：嵌輸出名與唯一識別，並發同目錄也不互撞。"""
    safe = re.sub(r"[^\w.-]+", "_", str(output_name or "clip")).strip("._") or "clip"
    token = f"{safe}_{uuid.uuid4().hex[:12]}"
    base = os.path.abspath(output_path)
    return (
        os.path.join(base, f"flv_temp_{token}.flv"),
        os.path.join(base, f"video_temp_{token}.m4s"),
        os.path.join(base, f"audio_temp_{token}.m4s"),
    )


_YOUTUBE_BOT_RE = re.compile(
    r"(?:sign\s+in\s+to\s+confirm[^\n]{0,160}\bnot\s+a\s+bot\b)"
    r"|(?:confirm\s+you.?re\s+not\s+a\s+bot)"
    r"|(?:detected\s+as\s+a\s+bot)|(?:bot\s*detection)",
    re.I,
)


def _youtube_bot_error(target, exc, action="下载") -> str | None:
    """YouTube 人機驗證報錯 → 簡短中文人話（保留目標識別，外露原文整段不進介面）。"""
    if not _YOUTUBE_BOT_RE.search(str(exc or "")):
        return None
    return (f"{target} {action}失败：YouTube 触发人机验证（Bot 检测），"
            f"请稍后重试，也可换一条候选视频或改用 B 站来源")

def _detect_bili_streams(detecter, high_res):
    """获取最佳媒体流: 返回列表中0是视频流，1是音频流"""
    # 只做 stream copy 封进 mp4，杜比视界/杜比音频这类流 muxer 不收 —— 两种画质档都得排除。
    # 旧代码只在低画质档排除，勾了高分辨率就会选到必然合并失败的流。
    # 这个盒子最后要 ** 展开成 detect_best_streams 的关键字参数，里面混着 bool 和
    # VideoQuality 枚举：不标注时被推成 dict[str, bool]，update(video_max_quality=枚举)
    # 就成了"枚举不是 bool"。
    quality_args: dict = dict(no_dolby_video=True, no_dolby_audio=True)
    if not high_res:
        quality_args.update(video_max_quality=video.VideoQuality._480P, no_hdr=True)
    try:
        return detecter.detect_best_streams(**quality_args)
    except AttributeError:
        # bilibili-api<=17.4.1 无法识别 hvc1/dvh1 等编码，会以 None 参与排序
        print("      -- [bilibili-api 选流失败，改用兼容模式挑选媒体流]")
        return _pick_bili_streams_compat(detecter, high_res)

async def bilibili_download(bvid, credential, output_name, output_path, high_res=False, p_index=0,
                            proxy=None):
    v = video.Video(bvid=bvid, credential=credential)
    download_url_data = await v.get_download_url(p_index)
    detecter = video.VideoDownloadURLDataDetecter(data=download_url_data)

    streams = _detect_bili_streams(detecter, high_res)
    is_flv_mp4 = detecter.check_flv_mp4_stream()
    # 取流结果先落到两个名字上再判空：判据本来就有三处要读 streams[0]/[1]，而下标表达式
    # 的判空结论传不进后面的分支（原来写成 `streams[0] is None or (not is_flv_mp4 and
    # streams[1] is None)`，静态检查在非 FLV 分支里认不出 streams[1] 已判过，一直报
    # "None 上没有 url"）。拆成局部变量后判据集合与文案都不变。
    video_stream, audio_stream = streams[0], streams[1]
    no_stream = f"{bvid} 第 {p_index + 1} 分P 没有可下载的媒体流（可能需要大会员权限，或该分P 尚未转码完成）"
    if video_stream is None:
        raise UserFacingDownloadError(no_stream)
    if not is_flv_mp4 and audio_stream is None:
        raise UserFacingDownloadError(no_stream)

    # 这里以前会 os.chdir 到 videos/downloads 好让临时文件用裸文件名。cwd 是整个进程共享的，
    # 下载几十秒里后台曲库线程按 './music_datasets/...' 这类相对路径落盘，数据就写进了
    # videos/downloads（实测会在那里建出 music_datasets/status）。现在一律绝对路径，不切目录。
    output_file = os.path.abspath(os.path.join(output_path, f"{output_name}.mp4"))
    os.makedirs(output_path, exist_ok=True)
    flv_temp, video_temp, audio_temp = _bili_temp_paths(output_name, output_path)

    if is_flv_mp4:
        # FLV 流下载（增加重试次数与备用镜像切换）
        flv_urls = _stream_candidate_urls(video_stream)
        flv_extra = {"backup_urls": flv_urls[1:]} if len(flv_urls) > 1 else {}
        await download_url_from_bili(flv_urls[0], flv_temp, f"{output_name} FLV 音视频", max_retries=5, proxy=proxy, **flv_extra)
        error = merge_streams([flv_temp], output_file)
        if error:
            kept = stash_failed_streams([flv_temp], output_name)
            raise UserFacingDownloadError(f"封装 FLV 失败: {error}（输入已保留为 {', '.join(kept)}）")
        if os.path.exists(flv_temp):
            os.remove(flv_temp)
        _write_bili_progress(f"下载完成，存储为: {output_name}.mp4", final=True)
    else:
        # MP4 流下载（音视频并行流式下载 + 重试与备用镜像切换）
        # 这句判空在使用点重复一遍：上面那句是 `not is_flv_mp4 and audio_stream is None`
        # 的合成式，"判过非空"这个结论在静态检查里带不进这个分支（运行时真到不了——
        # 上面已经拦过了）。放在下载之前，万一将来有人挪动守卫，也不会先落一半临时文件。
        if audio_stream is None:
            raise UserFacingDownloadError(no_stream)
        v_urls = _stream_candidate_urls(video_stream)
        a_urls = _stream_candidate_urls(audio_stream)
        v_extra = {"backup_urls": v_urls[1:]} if len(v_urls) > 1 else {}
        a_extra = {"backup_urls": a_urls[1:]} if len(a_urls) > 1 else {}
        await asyncio.gather(
            download_url_from_bili(v_urls[0], video_temp, f"{output_name} 视频流", max_retries=5, proxy=proxy, **v_extra),
            download_url_from_bili(a_urls[0], audio_temp, f"{output_name} 音频流", max_retries=5, proxy=proxy, **a_extra),
        )

        _write_bili_progress(f"{output_name} 下载完成，正在合并视频和音频", final=True)
        error = merge_streams([video_temp, audio_temp], output_file)
        if error:
            kept = stash_failed_streams([video_temp, audio_temp], output_name)
            raise UserFacingDownloadError(f"合并音视频失败: {error}（输入已保留为 {', '.join(kept)}）")
        for temp in (video_temp, audio_temp):
            if os.path.exists(temp):
                os.remove(temp)
        _write_bili_progress(f"合并完成，存储为: {output_name}.mp4", final=True)

class Downloader(ABC):
    """下载器契约。抽象方法的方法体只是 pass，不写返回类型时静态检查会把契约读成
    "-> None"：于是每个重写都报"与基类不兼容"，每个调用点都把拿到的列表当成 Optional
    （DataUtils 里那句 len(videos) 就是这么响的）。返回值写在签名上，契约才算说清楚。
    """

    @abstractmethod
    def search_video(self, keyword) -> list:
        """[{id, aid, title, duration, url}, ...]；没有命中返回空列表"""
        pass

    @abstractmethod
    def download_video(self, video_id, output_name, output_path, high_res=False, p_index=0):
        pass
    
    @abstractmethod
    def get_video_info(self, video_id) -> dict:
        """通过视频ID直接获取视频信息"""
        pass
    
    @abstractmethod
    def get_video_pages(self, video_id) -> list:
        """获取视频的分P信息（如果有）"""
        pass

class BilibiliQrCodeLoginSession:
    """
    Bilibili 网页端扫码登录会话

    不使用 login_v2.QrCodeLogin 取凭证：它的 WEB 分支从轮询结果的 url 查询参数里解析
    SESSDATA/bili_jct，而 B 站现在改为通过响应头 Set-Cookie 下发，导致取到的凭证是空的
    （表现为"扫码成功 → Credential 类未提供 bili_jct 或者为空"）。

    使用方式：
    1. 调用 generate_qrcode() 获取二维码图片
    2. 循环调用 check_state() 检查登录状态
    3. 登录成功后调用 get_credential() 获取凭证
    """
    def __init__(self, proxy=None):
        self._qr_key = None
        self._credential = None
        self._generated = False
        # 连不上 B 站的人才更需要代理：登录如果照直连走，代理用户会卡在"生成二维码失败"，
        # 根本到不了下载那一步。
        self._proxy = normalize_proxy(proxy)

    async def _request(self, api, params=None):
        async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=False,
                                     proxy=self._proxy) as sess:
            return await sess.get(api["url"], params=params)

    def generate_qrcode(self):
        """生成二维码，返回 PIL Image 对象"""
        import io
        from PIL import Image
        import qrcode

        async def _generate():
            api = login_v2.API["qrcode"]["web"]["get_qrcode_and_token"]
            resp = await self._request(api)
            data = (resp.json() or {}).get("data") or {}
            if not data.get("qrcode_key"):
                raise Exception(f"获取二维码失败：{resp.text[:200]}")
            self._qr_key = data["qrcode_key"]

            qr = qrcode.QRCode()
            qr.add_data(data["url"])
            buffer = io.BytesIO()
            qr.make_image().save(buffer, format="PNG")
            buffer.seek(0)
            self._generated = True
            return Image.open(buffer)
        return sync(_generate())

    def check_state(self):
        """
        轮询扫码状态；登录成功时从响应头取出完整 Cookie

        返回: (state, message)
            state: 'waiting' | 'confirmed' | 'success' | 'timeout' | 'error'
        """
        if not self._generated or not self._qr_key:
            return ('error', '请先生成二维码')
        if self._credential is not None:
            return ('success', '登录成功！')

        async def _poll():
            api = login_v2.API["qrcode"]["web"]["get_events"]
            return await self._request(api, params={"qrcode_key": self._qr_key,
                                                     "source": "main-fe-header"})
        try:
            resp = sync(_poll())
            payload = resp.json() or {}
        except Exception as e:
            return ('error', f'查询扫码状态失败：{e}')

        data = payload.get("data") or {}
        code = data.get("code", payload.get("code"))
        if code == 86101:
            return ('waiting', '咱就在这里，等扫这个二维码。')
        elif code == 86090:
            return ('confirmed', '扫完了，不点下确认吗？')
        elif code == 86038:
            return ('timeout', '当前二维码已过期，请刷新重试。')

        cookies = resp.cookies
        if not cookies.get("SESSDATA"):
            return ('error', f'登录未完成（code={code}），请重新扫码')

        credential_args = {
            "sessdata": cookies["SESSDATA"],
            "dedeuserid": cookies.get("DedeUserID", ""),
            "ac_time_value": data.get("refresh_token", ""),
        }
        if cookies.get("bili_jct"):
            credential_args["bili_jct"] = cookies["bili_jct"]
        if cookies.get("buvid3"):
            credential_args["buvid3"] = cookies["buvid3"]
        self._credential = Credential(**credential_args)
        return ('success', '登录成功！')

    def get_credential(self):
        """获取登录凭证，仅在登录成功后有效"""
        return self._credential


# 原 UI 專屬的掃碼登入對話框函式不搬（P5 改由 app_ui 用 core.oauth_utils 重寫）：
# 純邏輯的 BilibiliQrCodeLoginSession 留在本檔，UI 端只負責畫 QR 與輪詢狀態。

class BilibiliDownloader(Downloader):
    # def __init__(self, proxy=None, no_credential=False, credential_path="cred_datas/bilibili_cred.pkl", search_max_results=3):
    #     self.proxy = proxy
    #     self.search_max_results = search_max_results
        
    #     if no_credential:
    #         self.credential = None
    #         return
        
    #     self.credential = load_credential(credential_path)
    #     if self.credential:
    #         return
        
    #     for attempt in range(MAX_LOGIN_RETRIES):
    #         log_succ = self.log_in(credential_path)
    #         if log_succ:
    #             break  # 登录成功，退出循环
    #         print(f"正在尝试第 {attempt + 1} 次重新登录...")
    
    def __init__(self, proxy=None, no_credential=False, credential_path="cred_datas/bilibili_cred.pkl", search_max_results=5, search_scan_pages=2, skip_login=False):
        self.proxy = normalize_proxy(proxy)
        # 以前 self.proxy 只是存着没人读：界面勾了"使用代理"、B 站搜索/取信息/下载分片全部
        # 照直连走，用户以为自己已经挂上代理，于是风控问题怎么查都查不出来。
        # bilibili_api 的 API 调用走它自己的全局设置（set_proxy 会下发给已缓存的会话），
        # 分片下载走我们自己的 httpx，两边都要给。
        request_settings.set_proxy(self.proxy or "")
        self.search_max_results = search_max_results
        self.search_scan_pages = max(1, int(search_scan_pages or 1))
        # 憑證路徑一律解析成絕對路徑：core 不准依賴 cwd（相對路徑錨在應用根）。
        self.credential_path = resolve_app_path(credential_path)
        
        if no_credential:
            self.credential = None
            return
        
        self.credential, self.username = load_credential(self.credential_path)
        if self.credential:
            return
        
        # 如果跳过登录（用于已有独立登录流程的 GUI 等异步环境），则不自动登录
        if skip_login:
            self.credential = None
            return
        
        # 原有的自动登录逻辑（使用终端打印二维码）
        for attempt in range(MAX_LOGIN_RETRIES):
            log_succ = self._login_terminal(self.credential_path)
            # log_succ = self.log_in(credential_path)
            if log_succ:
                break  # 登录成功，退出循环
            print(f"正在尝试第 {attempt + 1} 次重新登录...")
    
    def get_credential_username(self):
        if not self.credential:
            return None
        return sync(user.get_self_info(self.credential))['name']

    # def log_in(self, credential_path):
    #     credential = login.login_with_qrcode() # 使用 Tkinter 窗口显示二维码登录
    #     try:
    #         credential.raise_for_no_bili_jct() # 判断是否成功
    #         credential.raise_for_no_sessdata() # 判断是否成功
    #     except:
    #         print("#####【登录失败，请重试】")
    #         return False
    #     print(f"#####【bilibili】登录成功：{sync(user.get_self_info(credential))['name']}】")
    #     self.credential = credential
    #     # 缓存凭证
    #     with open(credential_path, 'wb') as f:
    #         pickle.dump(credential, f)
    #     return True
    
    # def log_in(self, credential_path):
    #     """
    #     稳定版：所有 Tkinter 操作都在主线程，使用 after 轮询
    #     """
    #     # 创建窗口
    #     root = tk.Tk()
    #     root.title("哔哩哔哩登录")
    #     root.geometry("450x450")

    #     # 状态标签
    #     status_label = tk.Label(root, text="正在生成二维码...", font=("msyh", 20))
    #     status_label.pack(pady=10)

    #     # 二维码标签
    #     qr_label = tk.Label(root)
    #     qr_label.pack(pady=10)

    #     # 标志：用户是否手动关闭了窗口
    #     window_closed = False

    #     def on_closing():
    #         nonlocal window_closed
    #         window_closed = True
    #         root.destroy()

    #     root.protocol("WM_DELETE_WINDOW", on_closing)

    #     # 立即更新窗口
    #     root.update()

    #     # 存储登录结果
    #     login_result = [False]      # 用列表以便在嵌套函数中修改
    #     credential_result = [None]

    #     try:
    #         # 1. 生成二维码（同步，短暂阻塞，但有 update 保持响应）
    #         qr_login = login_v2.QrCodeLogin()
    #         sync(qr_login.generate_qrcode())

    #         if not qr_login.has_qrcode():
    #             status_label.config(text="生成二维码失败", fg="red")
    #             root.update()
    #             time.sleep(2)
    #             root.destroy()
    #             return False

    #         qr_picture = qr_login.get_qrcode_picture()

    #         # 获取图片数据
    #         if qr_picture.content:
    #             img_data = qr_picture.content
    #             qr_img = Image.open(io.BytesIO(img_data))
    #         else:
    #             import tempfile
    #             temp_path = tempfile.mktemp(suffix=".png")
    #             qr_picture.to_file(temp_path)
    #             qr_img = Image.open(temp_path)

    #         # 显示二维码
    #         qr_img_resized = qr_img.resize((350, 350), Image.Resampling.LANCZOS)
    #         photo = ImageTk.PhotoImage(qr_img_resized, master=root)  # 指定 master
    #         qr_label.config(image=photo)
    #         root.update()

    #         # 2. 轮询登录状态（使用 after，在主线程中执行）
    #         def poll_login():
    #             if window_closed or login_result[0]:  # 窗口已关闭或已登录成功，停止轮询
    #                 return

    #             try:
    #                 event = sync(qr_login.check_state())

    #                 if event == login_v2.QrCodeLoginEvents.SCAN:
    #                     status_label.config(text="请使用 哔哩哔哩 手机客户端扫描", fg="orange")
    #                 elif event == login_v2.QrCodeLoginEvents.CONF:
    #                     status_label.config(text="已扫描，请在您的手机上确认", fg="blue")
    #                 elif event == login_v2.QrCodeLoginEvents.DONE:
    #                     credential = qr_login.get_credential()
    #                     credential_result[0] = credential
    #                     login_result[0] = True
    #                     status_label.config(text="登录成功！", fg="green")
    #                     root.update()
    #                     time.sleep(0.5)
    #                     root.destroy()
    #                     return
    #                 elif event == login_v2.QrCodeLoginEvents.TIMEOUT:
    #                     status_label.config(text="二维码已过期", fg="red")
    #                     root.update()
    #                     time.sleep(2)
    #                     root.destroy()
    #                     return

    #                 # 继续轮询
    #                 root.after(1000, poll_login)

    #             except Exception as e:
    #                 print(f"轮询出错: {e}")
    #                 traceback.print_exc()
    #                 status_label.config(text="登录出错", fg="red")
    #                 root.after(2000, root.destroy)

    #         # 启动轮询（延迟1秒开始）
    #         root.after(1000, poll_login)

    #         # 运行主循环，直到窗口关闭
    #         root.mainloop()

    #     except Exception as e:
    #         print(f"登录异常: {e}")
    #         traceback.print_exc()
    #         try:
    #             status_label.config(text="错误", fg="red")
    #             root.update()
    #             time.sleep(2)
    #         except:
    #             pass
    #         root.destroy()

    #     # 主循环结束后，根据登录结果保存凭证
    #     if login_result[0] and credential_result[0]:
    #         try:
    #             credential = credential_result[0]
    #             credential.raise_for_no_bili_jct()
    #             credential.raise_for_no_sessdata()
    #             username = sync(user.get_self_info(credential))['name']
    #             print(f"#####【bilibili】登录成功：{username}")
    #             self.credential = credential
    #             with open(credential_path, 'wb') as f:
    #                 pickle.dump(credential, f)
    #             return True
    #         except Exception as e:
    #             print(f"凭证验证失败: {e}")
    #             traceback.print_exc()
    #             return False
    #     else:
    #         if window_closed:
    #             print("用户取消登录")
    #         else:
    #             print("登录失败")
    #         return False
    
    def _login_terminal(self, credential_path):
        """
        使用终端打印二维码的方式登录（fallback 方案）
        """
        async def _login():
            qr = login_v2.QrCodeLogin(platform=login_v2.QrCodeLoginChannel.WEB)
            # 生成二维码
            await qr.generate_qrcode()
            
            # ✅ 正确：使用 get_qrcode_terminal() 获取终端显示的二维码字符画
            qr_terminal_str = qr.get_qrcode_terminal()
            print("\n请使用哔哩哔哩客户端扫描以下二维码登录：")
            print(qr_terminal_str)
            
            # 轮询检查登录状态
            while True:
                if qr.has_done():
                    return qr.get_credential()
                
                state = await qr.check_state()
                
                if state == login_v2.QrCodeLoginEvents.DONE:
                    print("\n登录成功！")
                    return qr.get_credential()
                elif state == login_v2.QrCodeLoginEvents.TIMEOUT:
                    print("\n二维码已过期")
                    return None
                elif state == login_v2.QrCodeLoginEvents.SCAN:
                    print("\r正在等待扫描...", end="", flush=True)
                elif state == login_v2.QrCodeLoginEvents.CONF:
                    print("\r点下确认啊！", end="", flush=True)
                
                await asyncio.sleep(1)
        
        credential = sync(_login())
        
        if credential is None:
            print("\n#####【登录失败，请重试】")
            return False
        
        try:
            credential.raise_for_no_bili_jct()
            credential.raise_for_no_sessdata()
        except Exception as e:
            print(f"\n#####【登录失败，请重试】({type(e).__name__}: {e})")
            return False
        
        print(f"\n#####【登录bilibili成功，登录账号为：{sync(user.get_self_info(credential))['name']}】")
        self.credential = credential
        # 憑證路徑已錨在應用根（core.paths.resolve_app_path）；首次登入時 cred_datas/ 可能
        # 還不存在，先建目錄再寫，否則 open() 會丟 FileNotFoundError 而看起來像登入失敗。
        folder = os.path.dirname(credential_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(credential_path, 'wb') as f:
            pickle.dump(credential, f)
        return True
    
    # def _login_terminal(self, credential_path):
    #     """
    #     使用终端打印二维码的方式登录（fallback 方案）
    #     """
    #     import qrcode_terminal
        
    #     async def _login():
    #         qr = login_v2.QrCodeLogin(platform=login_v2.QrCodeLoginChannel.WEB)
    #         await qr.generate_qrcode()
            
    #         # 获取二维码链接并在终端打印
    #         qr_url = qr.generate_qrcode()
    #         print("\n请使用哔哩哔哩客户端扫描以下二维码登录：")
    #         qrcode_terminal.qrcode(qr_url)
    #         print("\n或访问以下链接扫码：")
    #         print(qr_url)
            
    #         # 轮询检查登录状态
    #         while True:
    #             if qr.has_done():
    #                 return qr.get_credential()
                
    #             state = await qr.check_state()
                
    #             if state == login_v2.QrCodeLoginEvents.DONE:
    #                 return qr.get_credential()
    #             elif state == login_v2.QrCodeLoginEvents.TIMEOUT:
    #                 print("\n二维码已过期")
    #                 return None
    #             elif state == login_v2.QrCodeLoginEvents.SCAN:
    #                 print("\r已扫描，请在手机上确认登录...", end="", flush=True)
    #             elif state == login_v2.QrCodeLoginEvents.CONF:
    #                 print("\r已确认，正在登录...", end="", flush=True)
                
    #             await asyncio.sleep(1)
        
    #     credential = sync(_login())
        
    #     if credential is None:
    #         print("\n#####【登录失败，请重试】")
    #         return False
        
    #     try:
    #         credential.raise_for_no_bili_jct()
    #         credential.raise_for_no_sessdata()
    #     except:
    #         print("\n#####【登录失败，请重试】")
    #         return False
        
    #     print(f"\n#####【登录bilibili成功，登录账号为：{sync(user.get_self_info(credential))['name']}】")
    #     self.credential = credential
    #     with open(credential_path, 'wb') as f:
    #         pickle.dump(credential, f)
    #     return True
    
    def set_credential(self, credential):
        """设置凭证（供独立登录流程扫码成功后手动设置，例如 app_ui 的 NiceGUI 登入）"""
        self.credential = credential
    
    def search_video(self, keyword): 
        # 每页向 B 站取 50 条候选（实测 page_size 50 为单请求上限），排名和截断交给上层按曲名/难度做
        videos = []
        for page in range(1, self.search_scan_pages + 1):
            results = sync(
                search.search_by_type(keyword=keyword, 
                                      search_type=search.SearchObjectType.VIDEO,
                                      order_type=search.OrderVideo.TOTALRANK,
                                      order_sort=0,  # 由高到低
                                      page=page,
                                      page_size=SEARCH_SCAN_SIZE)
            )
            if 'result' not in results:
                if page == 1:
                    print(f"搜索结果异常，请检查如下输出：")
                    print(results)
                break
            batch = results['result']
            if not batch:
                break

            for each in batch:
                vid = each.get('bvid')
                if not vid:
                    continue
                # 搜索接口已带标题与时长，不再逐条请求视频详情：否则一次搜索就是几十次请求，很容易触发风控
                videos.append({
                    "id": vid,
                    "aid": each.get('aid', 0),
                    "title": remove_html_tags_and_invalid_chars(each.get('title', '')),
                    "duration": convert_duration_to_seconds(each.get('duration', 0)),
                    "url": BILI_URL_PREFIX + vid,
                })
            if len(batch) < SEARCH_SCAN_SIZE:
                break  # 不足一页说明没有更多结果
        return videos

    def download_video(self, video_id, output_name, output_path, high_res=False, p_index=0):
        if not self.credential:
            print(f"Warning: 未成功配置bilibili登录凭证，下载视频可能失败！")
        # 使用异步方法下载
        result = asyncio.run(
            bilibili_download(bvid=video_id, 
                              credential=self.credential, 
                              output_name=output_name, 
                              output_path=output_path,
                              high_res=high_res,
                              p_index=p_index,
                              proxy=self.proxy)
        )

    def get_video_info(self, video_id):
        # 获取视频信息
        v = video.Video(bvid=video_id, credential=self.credential)
        info = sync(v.get_info())

        # 返回符合存档格式的match_info信息
        match_info = {
            "id": info.get("bvid", ""),
            "aid": info.get("aid", 0),
            "title": info.get("title", ""),
            "duration": info.get("duration", 0),
            "page_count": len(info.get("pages", [])),
            "p_index": info.get("p_index", 0),
            "url": BILI_URL_PREFIX + info.get("bvid", ""),
        }
        return match_info

    def get_video_pages(self, video_id):
        # 获取视频分p信息
        v = video.Video(bvid=video_id, credential=self.credential)
        pages = sync(v.get_pages())
        
        page_info = []

        for each in pages:
            page_info.append({
                "cid": each.get("cid", 0),
                "page": each.get("page", 0),
                "part": remove_html_tags_and_invalid_chars(each.get("part", "")),
                "duration": each.get("duration", 0)
            })

        return page_info

    def search_video_from_playlist(self, playlist_id, keyword=None):
        """从Bilibili合集/收藏夹中获取所有视频"""
        from bilibili_api.favorite_list import FavoriteList, FavoriteListType
        from bilibili_api.channel_series import ChannelSeries, ChannelSeriesType

        playlist_id = str(playlist_id).strip()

        # BV号：当作单视频分P处理
        if playlist_id.upper().startswith('BV'):
            try:
                pages = self.get_video_pages(playlist_id)
                info = self.get_video_info(playlist_id)
                bv_videos = []
                for i, page in enumerate(pages):
                    bv_videos.append({
                        'id': info['id'], 'pure_id': info['id'],
                        'title': page['part'], 'url': info['url'],
                        'duration': page['duration'],
                        'page_count': len(pages), 'p_index': i,
                    })
                return bv_videos
            except Exception as e:
                raise Exception(f"获取BV号分P失败: {e}")

        # 数字ID
        if not playlist_id.isdigit():
            import re
            nums = re.findall(r'\d+', playlist_id)
            if nums:
                playlist_id = nums[-1]
            else:
                raise Exception("无法识别列表ID")

        list_id = int(playlist_id)
        all_videos = []
        errors = []

        # 策略1：收藏夹
        try:
            fl = FavoriteList(type_=FavoriteListType.VIDEO, media_id=list_id, credential=self.credential)
            info = sync(fl.get_info())
            if not info:
                raise Exception("信息为空")
            page = 1
            while True:
                data = sync(fl.get_content(page=page))
                medias = data.get('medias') or []
                if not medias:
                    break
                for m in medias:
                    bvid = m.get('bvid', '')
                    title = m.get('title', '')
                    duration = m.get('duration', 0)
                    if not bvid or not title:
                        continue
                    all_videos.append({
                        'id': bvid, 'pure_id': bvid,
                        'title': remove_html_tags_and_invalid_chars(title),
                        'url': BILI_URL_PREFIX + bvid, 'duration': duration,
                        'page_count': 1, 'p_index': 0,
                    })
                if not data.get('has_more'):
                    break
                page += 1
            if all_videos:
                return all_videos
        except Exception as e:
            errors.append(f"收藏夹: {e}")

        # 策略2：合集 — 两种类型都试，取最优
        best_videos = []
        for type_ in [ChannelSeriesType.SERIES, ChannelSeriesType.SEASON]:
            try:
                cs = ChannelSeries(type_=type_, id_=list_id, credential=self.credential)
                page = 1
                type_videos = []
                while True:
                    data = sync(cs.get_videos(pn=page, ps=100))
                    archives = data.get('archives') or []
                    if not archives:
                        break
                    for a in archives:
                        bvid = a.get('bvid', '')
                        title = a.get('title', '')
                        duration = a.get('duration', 0)
                        if not bvid or not title:
                            continue
                        type_videos.append({
                            'id': bvid, 'pure_id': bvid,
                            'title': remove_html_tags_and_invalid_chars(title),
                            'url': BILI_URL_PREFIX + bvid, 'duration': duration,
                            'page_count': 1, 'p_index': 0,
                        })
                    page += 1
                if len(type_videos) > len(best_videos):
                    best_videos = type_videos
            except Exception as e:
                errors.append(f"合集(type_{type_.value})")
                continue

        if best_videos:
            return best_videos

        raise Exception(f"获取Bilibili列表失败: {'; '.join(errors)}")


YTDLP_FORMAT_HIGH = "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b"
YTDLP_FORMAT_LOW = "b[ext=mp4]/b"


def _detect_js_runtime() -> dict:
    """探测 yt-dlp 可挂载的 JS runtime：先用随包 QuickJS，再扫 PATH。"""
    bundled = os.path.join(APP_ROOT, "qjs.exe" if os.name == "nt" else "qjs")
    candidates = [("quickjs", bundled)]
    for name, command in (("node", "node"), ("deno", "deno"),
                          ("bun", "bun"), ("quickjs", "qjs")):
        candidates.append((name, shutil.which(command) or ""))
    for name, path in candidates:
        if path and os.path.isfile(path):
            return {name: {"path": path}}
    return {}


def _detect_ffmpeg() -> str:
    """项目统一解析的 ffmpeg 路径；没找到时回空串，不阻断 yt-dlp 初始化。"""
    try:
        return get_ffmpeg_binary()
    except Exception:  # noqa: BLE001 - 环境没 ffmpeg 时交给 yt-dlp 原行为
        return ""


class YtDlpDownloader(Downloader):
    """用 yt-dlp 走的 YouTube 通路。

    yt-dlp 對 Google 的機器人風控處理得好，也能直接沿用瀏覽器登入態。
    """

    def __init__(self, proxy=None, search_max_results=5, search_scan_pages=2,
                 cookies_from_browser=None, cookies_file=None, channel=None):
        self.channel = (channel or '').strip()
        self.proxy = normalize_proxy(proxy)
        self.search_max_results = max(1, int(search_max_results or 5))
        self.search_scan_pages = max(1, int(search_scan_pages or 2))
        self.cookies_from_browser = str(cookies_from_browser or '').strip().lower() or None
        self.cookies_file = str(cookies_file or '').strip() or None

    # --- 内部 ---
    def _opts(self, **extra):
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "socket_timeout": 20,
            "retries": 2,
        }
        if self.proxy:
            opts["proxy"] = self.proxy
        if self.cookies_file:
            opts["cookiefile"] = self.cookies_file
        elif self.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
        js_runtimes = _detect_js_runtime()
        if js_runtimes:
            opts["js_runtimes"] = js_runtimes
        ffmpeg = _detect_ffmpeg()
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        opts.update(extra)
        return opts

    @staticmethod
    def _entry_to_video(entry):
        vid = entry.get("id")
        if not vid:
            return None
        return {
            "id": vid,
            "aid": vid,
            "title": entry.get("title") or "",
            "duration": entry.get("duration"),
            "url": entry.get("url") or f"https://www.youtube.com/watch?v={vid}",
            "author": entry.get("uploader") or entry.get("channel") or "",
        }

    # --- 契约 ---
    def search_video(self, keyword) -> list:
        import yt_dlp

        want = self.search_max_results * self.search_scan_pages

        def collect(url):
            with yt_dlp.YoutubeDL(self._opts(extract_flat="in_playlist", skip_download=True)) as ydl:
                info = ydl.extract_info(url, download=False)
            found = []
            for entry in (info or {}).get("entries") or []:
                v = self._entry_to_video(entry)
                if v:
                    found.append(v)
                if len(found) >= want:
                    break
            return found

        # 先在该频道里搜：去掉高频通用词（CHUNITHM / 譜面確認），免得短曲名被挤出前几十条；
        # 频道结果里若一条都没包含曲名，或搜索报错，自动退回全站搜索。
        if self.channel:
            ch_kw = re.sub(
                r"\b(?:CHUNITHM)\b|譜面確認|谱面确认|チュウニズム",
                " ",
                keyword,
                flags=re.IGNORECASE,
            )
            ch_kw = re.sub(r"\s+", " ", ch_kw).strip() or keyword
            song_only = re.sub(
                r"\b(?:BASIC|ADVANCED|EXPERT|MASTER|ULTIMA)\b",
                " ",
                ch_kw,
                flags=re.IGNORECASE,
            )
            song_probe = re.sub(r"\s+", "", song_only).lower()

            base = self.channel.rstrip('/')
            if not base.startswith('http'):
                base = 'https://www.youtube.com/' + (base if base.startswith('@') else '@' + base)
            url = f"{base}/search?query={quote(ch_kw)}"
            try:
                ch_hits = collect(url)
            except Exception as exc:
                print(f"[yt-dlp] 频道搜索失败，退回全站：{exc}")
                ch_hits = []
            if ch_hits:
                if not song_probe or any(
                    song_probe in re.sub(r"\s+", "", str(v.get("title") or "")).lower()
                    for v in ch_hits
                ):
                    print(f"[yt-dlp] 「{ch_kw}」在频道内搜到 {len(ch_hits)} 条")
                    return ch_hits
                print(f"[yt-dlp] 频道结果未命中曲名「{song_only.strip()}」，改全站搜")
            else:
                print("[yt-dlp] 频道内没搜到，改全站搜")

        try:
            out = collect(f"ytsearch{want}:{keyword}")
        except Exception as exc:
            bot_message = _youtube_bot_error(keyword, exc, action="搜索")
            if bot_message:
                raise UserFacingDownloadError(bot_message) from exc
            raise
        print(f"[yt-dlp] 「{keyword}」搜到 {len(out)} 条")
        return out

    def get_video_info(self, video_id) -> dict:
        import yt_dlp

        url = (video_id if str(video_id).startswith("http")
               else f"https://www.youtube.com/watch?v={video_id}")
        try:
            with yt_dlp.YoutubeDL(self._opts(extract_flat=True, skip_download=True)) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as exc:
            bot_message = _youtube_bot_error(video_id, exc, action="获取信息")
            if bot_message:
                raise UserFacingDownloadError(bot_message) from exc
            raise
        return self._entry_to_video(info or {}) or {}

    def get_video_pages(self, video_id) -> list:
        # YouTube 没有分P概念
        return []

    def download_video(self, video_id, output_name, output_path, high_res=False, p_index=0):
        import yt_dlp

        os.makedirs(output_path, exist_ok=True)
        fmt = YTDLP_FORMAT_HIGH if high_res else YTDLP_FORMAT_LOW
        opts = self._opts(
            format=fmt,
            outtmpl=os.path.join(output_path, f"{output_name}.%(ext)s"),
            merge_output_format="mp4",
            quiet=False,
            noprogress=False,
        )
        url = video_id if str(video_id).startswith("http") else f"https://www.youtube.com/watch?v={video_id}"
        print(f"[yt-dlp] 开始下载：{output_name} ({url})", flush=True)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception as exc:
            bot_message = _youtube_bot_error(video_id, exc)
            if bot_message:
                raise UserFacingDownloadError(bot_message) from exc
            raise UserFacingDownloadError(f"{video_id} 下载失败：{exc}")
        for ext in ("mp4", "mkv", "webm"):
            cand = os.path.join(output_path, f"{output_name}.{ext}")
            if os.path.exists(cand):
                return cand
        raise UserFacingDownloadError(f"{video_id} 下载完成但找不到输出文件（{output_name}.*）")


def create_downloader(settings):
    """按设置字典构造下载器实例（纯工厂，不含 UI 与登录交互）"""
    downloader_type = settings.get('downloader')
    proxy = settings['proxy_address'] if settings.get('use_proxy') else None
    max_results = settings.get('search_max_results', 5)
    scan_pages = max(1, int(settings.get('search_scan_pages', 2) or 2))

    if downloader_type in ("yt-dlp", "youtube"):
        return YtDlpDownloader(
            proxy=proxy, search_max_results=max_results, search_scan_pages=scan_pages,
            cookies_from_browser=settings.get("cookies_from_browser"),
            cookies_file=settings.get("cookies_file"),
            channel=settings.get("youtube_channel"),
        )

    if downloader_type == "bilibili":
        return BilibiliDownloader(
            proxy=proxy, no_credential=settings.get('no_credential'),
            credential_path=CREDENTIAL_PATH,
            search_max_results=max_results, search_scan_pages=scan_pages, skip_login=True
        )

    raise ValueError(f"未配置正确的下载器类型：{downloader_type!r}，请重新确认抓取设置")
