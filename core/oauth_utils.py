"""
查分器 OAuth 核心模块：纯数据 + 令牌接口（授权码 + PKCE，公开客户端）

支持两家查分器，两者均为公开客户端，换票与刷新都不需要 client_secret：

落雪（参考 lxns-OAuth-test.py，已实测通过）
- 授权端点: https://maimai.lxns.net/oauth/authorize
- 令牌端点: https://maimai.lxns.net/api/v0/oauth/token
- 成绩端点: https://maimai.lxns.net/api/v0/user/chunithm/player/bests

水鱼（参考 OAuth-test.py，已实测通过）
- 授权端点: https://auth.diving-fish.com/oauth/authorize
- 令牌端点: https://auth.diving-fish.com/oauth/token
- 成绩端点: https://www.diving-fish.com/api/chunithmprober/query/player
  （该接口文档标注「无需验证」，但服务端用 oauth_optional_required 装饰，
    带 Bearer 时身份直接取自令牌，请求体只需是合法 JSON、不必含 username/qq）

本模块只保留「纯数据」与「令牌接口」：端点/客户端配置、PKCE 工具、换票/刷新、
令牌落盘与读取。浏览器登录流程（起本地回调 HTTP 服务、接授权码、写结果给界面轮询）
在 `app_ui/oauth_login.py`——那部分要开监听端口、要生成提示页，属于 UI 侧职责，
放进 core 会让 core 反向依赖界面形态。core 也不 import 介面框架或舊 utils 套件。

令牌位置：`core.paths.resolve_app_path("cred_datas")`，锚在应用根（APP_ROOT）下，
与 `core.crawler.CREDENTIAL_PATH`（APP_ROOT/cred_datas/bilibili_cred.pkl）同一口径。
- lxns_oauth.json / fish_oauth.json  已登录令牌（cred_datas/ 已被 .gitignore 忽略）
- 目录随首次写令牌创建；**旧版按 cwd 相对路径写在别处的令牌不会自动迁移**，
  首次登录后在新位置重新落盘即可，旧文件可手动丢弃。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time

import requests

from core.paths import resolve_app_path

# ==================== 回调地址（纯数据；换票请求需要与之一致的 redirect_uri） ====================
# 必须与两家开发者控制台里登记的回调地址完全一致（水鱼明写：协议、端口、路径、尾斜杠都计入比较）。
# 具体监听由 app_ui/oauth_login.py 负责，这里只导出「登记的值」给换票请求与登录流程共用。
OAUTH_CALLBACK_PORT = 8599
OAUTH_REDIRECT_URI = f"http://localhost:{OAUTH_CALLBACK_PORT}"

# 一次授权等待回调的上限（秒）。水鱼授权码本身 60 秒即过期，超这个时间就该重新发起
OAUTH_WAIT_SECONDS = 300

# ==================== 落雪 OAuth 配置（公开客户端，client_id 可公开） ====================
LXNS_CLIENT_ID = "1cbbff57-87a5-4d5c-8cc9-584a6e05d9b3"
LXNS_SCOPE = "read_player"
LXNS_BASE_URL = "https://maimai.lxns.net"

LXNS_AUTHORIZE_URL = f"{LXNS_BASE_URL}/oauth/authorize"
LXNS_TOKEN_URL = f"{LXNS_BASE_URL}/api/v0/oauth/token"
LXNS_BESTS_URL = f"{LXNS_BASE_URL}/api/v0/user/chunithm/player/bests"
# 玩家全部成绩。read_player 的官方描述就是「读取玩家信息、谱面成绩和历史成绩」，
# 所以这个接口在既有授权范围内，老用户无需重新走一遍授权
LXNS_SCORES_URL = f"{LXNS_BASE_URL}/api/v0/user/chunithm/player/scores"

# 令牌目录锚在应用根：cwd 可能被 cli 的 enter_data_root() 改到数据根（甚至只读的
# 冻结旧仓库），相对路径会把令牌写进别人家目录或直接写失败。
CRED_DIR = resolve_app_path("cred_datas")
LXNS_TOKEN_FILE = os.path.join(CRED_DIR, "lxns_oauth.json")

# ==================== 水鱼 OAuth 配置（公开客户端，client_id 可公开） ====================
FISH_CLIENT_ID = "fb8059557cf1ec6aeaaefc3181825f25"
# 只申请只读成绩权限：openid 换来的 id_token 实测仅含 sub（即 Player.id），
# 而 /query/player 顶层已返回 username / nickname，多申请一个 scope 没有收益
FISH_SCOPE = "chunithm.records.read"
FISH_BASE_URL = "diving-fish.com"

FISH_AUTHORIZE_URL = f"https://auth.{FISH_BASE_URL}/oauth/authorize"
FISH_TOKEN_URL = F"https://auth.{FISH_BASE_URL}/oauth/token"
FISH_QUERY_PLAYER_URL = F"https://www.{FISH_BASE_URL}/api/chunithmprober/query/player"
# 每谱面一条历史最佳，支持服务端过滤参数；沿用已授权的 chunithm.records.read
FISH_PLAYER_RECORDS_URL = F"https://www.{FISH_BASE_URL}/api/chunithmprober/player/records"
# 以下两个无需验证，不占水鱼 200 次/日的认证调用配额
FISH_MUSIC_DATA_URL = F"https://www.{FISH_BASE_URL}/api/chunithmprober/music_data"
FISH_LATEST_VERSION_URL = F"https://www.{FISH_BASE_URL}/api/chunithmprober/latest_version"

FISH_TOKEN_FILE = os.path.join(CRED_DIR, "fish_oauth.json")

# access token 过期前的提前量（秒），避免临界时刻使用过期令牌
EXPIRY_MARGIN = 30

# 水鱼刷新令牌每次使用都会轮换，且复用已作废的旧令牌会吊销整条令牌链
# （连新签发的也一起失效），因此同进程内的刷新必须串行。
# v2 是单进程多会话，仍可能有并发刷新，锁保留。旧版为应对旧界面框架
# 文件监视器重载模块而放在 sys 运行时盒子里，v2 没有模块重载，模块级锁足够。
_fish_refresh_lock = threading.Lock()


def _ensure_cred_dir():
    os.makedirs(CRED_DIR, exist_ok=True)


# ==================== PKCE 工具 ====================
def generate_code_verifier():
    """生成 code_verifier (43-128 字符)"""
    return secrets.token_urlsafe(64)


def generate_code_challenge(verifier):
    """SHA256 hash + Base64URL encode"""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


# ==================== 落雪令牌流程 ====================
def exchange_lxns_token(code, verifier):
    """授权码换 token（PKCE，公开客户端不传 client_secret）"""
    if not LXNS_CLIENT_ID:
        raise RuntimeError("落雪 OAuth 功能暫停使用（尚未設定 LXNS_CLIENT_ID）")
    response = requests.post(LXNS_TOKEN_URL, data={
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": OAUTH_REDIRECT_URI,
        "client_id": LXNS_CLIENT_ID,
        "code_verifier": verifier,
    }, timeout=10)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


def refresh_lxns_token(refresh_token):
    """尝试刷新 access token（落雪是否支持刷新以实测为准，失败时抛出）"""
    if not LXNS_CLIENT_ID:
        raise RuntimeError("落雪 OAuth 功能暫停使用（尚未設定 LXNS_CLIENT_ID）")
    response = requests.post(LXNS_TOKEN_URL, data={
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": LXNS_CLIENT_ID,
    }, timeout=10)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


# ==================== 令牌持久化 ====================
def save_lxns_token(token_data):
    """
    保存令牌，附带本地时间戳用于计算过期时刻。

    注意：落雪换票/刷新响应的令牌字段嵌套在 data 内
    （{success, code, data: {access_token, expires_in, refresh_token, ...}}），
    这里将 data 提升到顶层，保证 get_lxns_access_token 能正确读取。
    """
    if isinstance(token_data.get("data"), dict):
        token_data = {**token_data, **token_data.pop("data")}
    _ensure_cred_dir()
    token_data["saved_at"] = time.time()
    if token_data.get("expires_in"):
        token_data["expires_at"] = time.time() + token_data["expires_in"]
    # 原子替换：截断写会变成下次 load_lxns_token 的 JSONDecodeError，而那条路径是
    # "损坏 → 返回 None"，用户只看到"未登录"，完全不知道令牌其实还在、只是被写坏了。
    tmp_file = f"{LXNS_TOKEN_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(token_data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, LXNS_TOKEN_FILE)
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)


def load_lxns_token():
    """读取令牌信息，不存在或损坏返回 None（兼容旧版嵌套 data 格式）"""
    try:
        with open(LXNS_TOKEN_FILE, encoding="utf-8") as f:
            token_data = json.load(f)
        if isinstance(token_data.get("data"), dict):
            token_data = {**token_data, **token_data.pop("data")}
        return token_data
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def clear_lxns_token():
    """删除已保存的令牌（登出 / 令牌失效时）"""
    if os.path.exists(LXNS_TOKEN_FILE):
        os.remove(LXNS_TOKEN_FILE)


def _usable_lxns_token(token_data, stale_token):
    """磁盘上的令牌是否可用；stale_token 非空时排除掉那个刚吃过 401 的令牌"""
    access_token = token_data.get("access_token")
    expires_at = token_data.get("expires_at")
    if not access_token or not expires_at:
        return None
    if time.time() >= expires_at - EXPIRY_MARGIN:
        return None
    if stale_token is not None and access_token == stale_token:
        return None
    return access_token


def get_lxns_access_token(stale_token=None):
    """
    获取可用的 access token：
    - 未过期 → 直接返回
    - 已过期（或 stale_token 表明它已被服务端拒绝）且保存了 refresh_token → 尝试刷新，成功则持久化新令牌并返回
    - 其余情况 → 清除令牌并返回 None（需重新授权）

    Args:
        stale_token: 调用方刚用这个令牌收到过 401（RFC 6750 语义即「该刷新了」）。
            不传的话时钟未过期就会原样重发，第二次还是 401。
    """
    if not LXNS_CLIENT_ID:
        return None
    token_data = load_lxns_token()
    if not token_data:
        return None

    access_token = _usable_lxns_token(token_data, stale_token)
    if access_token:
        return access_token

    # 过期：尝试刷新
    refresh_token = token_data.get("refresh_token")
    if refresh_token:
        try:
            new_data = refresh_lxns_token(refresh_token)
            # 若响应未签发新的 refresh token 则沿用旧的（避免丢失）
            new_data.setdefault("refresh_token", refresh_token)
            save_lxns_token(new_data)
            return new_data.get("access_token")
        except (requests.ConnectionError, requests.Timeout) as e:
            # 传输入口失败（断网、超时、代理不通）不等于这个 refresh_token 作废。
            # 旧写法 except Exception: pass 后直接 clear_lxns_token()，一次网络抖动就把
            # 用户推去重走整条浏览器授权。令牌留着，下次再试。
            print(f"落雪令牌刷新未能完成（网络：{e}），已保留现有 refresh_token")
            return None
        except Exception as e:
            # 上游明确拒绝（HTTP 错误码 / success=false）才是真作废
            print(f"落雪令牌刷新被上游拒绝: {e}，需要重新授权")

    clear_lxns_token()
    return None


def is_lxns_logged_in():
    """是否处于已登录状态（有可用的 access token）"""
    return get_lxns_access_token() is not None


# ==================== 水鱼令牌流程 ====================
def exchange_fish_token(code, verifier):
    """授权码换 token（PKCE，公开客户端不传 client_secret）"""
    response = requests.post(FISH_TOKEN_URL, data={
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": OAUTH_REDIRECT_URI,
        "client_id": FISH_CLIENT_ID,
        "code_verifier": verifier,
    }, timeout=10)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


def refresh_fish_token(refresh_token):
    """刷新 access token（水鱼实测支持，且每次刷新都会轮换 refresh_token）"""
    response = requests.post(FISH_TOKEN_URL, data={
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": FISH_CLIENT_ID,
    }, timeout=10)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


# ==================== 水鱼令牌持久化 ====================
def save_fish_token(token_data):
    """
    保存令牌，附带本地时间戳用于计算过期时刻。
    水鱼响应是扁平结构（access_token / expires_in / refresh_token / scope），无需拆包。

    用临时文件 + os.replace 原子写入：刷新令牌轮换后若写入中途失败，
    旧的已作废、新的没落盘，整条令牌链就废了，用户只能重新走浏览器授权。
    """
    _ensure_cred_dir()
    token_data["saved_at"] = time.time()
    if token_data.get("expires_in"):
        token_data["expires_at"] = time.time() + token_data["expires_in"]
    tmp_file = FISH_TOKEN_FILE + ".tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(token_data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_file, FISH_TOKEN_FILE)


def load_fish_token():
    """读取令牌信息，不存在或损坏返回 None"""
    try:
        with open(FISH_TOKEN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def clear_fish_token():
    """删除已保存的令牌（登出 / 令牌失效时）"""
    if os.path.exists(FISH_TOKEN_FILE):
        os.remove(FISH_TOKEN_FILE)


def _usable_fish_token(token_data, stale_token):
    """磁盘上的令牌是否可用；stale_token 非空时排除掉那个刚吃过 401 的令牌"""
    access_token = token_data.get("access_token")
    expires_at = token_data.get("expires_at")
    if not access_token or not expires_at:
        return None
    if time.time() >= expires_at - EXPIRY_MARGIN:
        return None
    if stale_token is not None and access_token == stale_token:
        return None
    return access_token


def get_fish_access_token(stale_token=None):
    """
    获取可用的 access token：
    - 未过期 → 直接返回
    - 已过期（或 stale_token 表明它已被服务端拒绝）且有 refresh_token → 刷新、持久化后返回
    - 其余情况 → 清除令牌并返回 None（需重新授权）

    Args:
        stale_token: 调用方刚用这个令牌收到过 401（RFC 6750 语义即「该刷新了」）。
            传它可避免重复刷新：若磁盘上的令牌已被其他线程换成新值，直接复用新值。
    """
    token_data = load_fish_token()
    if not token_data:
        return None

    access_token = _usable_fish_token(token_data, stale_token)
    if access_token:
        return access_token

    with _fish_refresh_lock:
        # 等锁期间可能已有别的线程刷新完成，重读磁盘再判一次，避免重复轮换
        token_data = load_fish_token()
        if not token_data:
            return None
        access_token = _usable_fish_token(token_data, stale_token)
        if access_token:
            return access_token

        refresh_token = token_data.get("refresh_token")
        if not refresh_token:
            clear_fish_token()
            return None
        try:
            new_data = refresh_fish_token(refresh_token)
        except Exception:
            clear_fish_token()  # 刷新失败说明授权已不可用，清掉让界面回到「去授权」
            return None
        # 响应按理会带轮换后的新 refresh_token；万一缺失就沿用旧的，避免断链
        new_data.setdefault("refresh_token", refresh_token)
        save_fish_token(new_data)
        return new_data.get("access_token")


def is_fish_logged_in():
    """是否处于已登录状态（有可用的 access token）"""
    return get_fish_access_token() is not None
