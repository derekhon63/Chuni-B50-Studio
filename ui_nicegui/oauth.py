"""
查分器 OAuth 登录流程：起本地回环回调服务 + 生成授权链接 + 授权结果交接。

从 `core/oauth_utils.py` 拆出（2026-12-09，硬规则 2：core 只留纯数据与令牌接口）。
这里只放「流程」：监听 8599 收授权码、核对 state、换票落盘、把结果留给界面轮询。

刻意不 import 介面框架：只用标准库 + core，这样测试不必启动 UI 就能验回调逻辑；
真正把链接交给浏览器打开的是调用方（介面侧用 window.open，授权入口必须是
用户手势打开的浮窗，否则浏览器不允许脚本关闭该标签页，也拿不到 opener）。

core 侧的 `core.oauth_utils` 负责端点/客户端配置、PKCE、换票/刷新与令牌落盘；
本模块只调用它们，令牌文件格式与路径都不在这里定义。
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from core.oauth_utils import (
    FISH_AUTHORIZE_URL,
    FISH_CLIENT_ID,
    FISH_SCOPE,
    LXNS_AUTHORIZE_URL,
    LXNS_CLIENT_ID,
    LXNS_SCOPE,
    OAUTH_CALLBACK_PORT,
    OAUTH_REDIRECT_URI,
    OAUTH_WAIT_SECONDS,
    exchange_fish_token,
    exchange_lxns_token,
    generate_code_challenge,
    generate_code_verifier,
    save_fish_token,
    save_lxns_token,
)
from ui_nicegui import i18n

# 两家的差异只在授权端点、client_id、scope 与换票/落盘函数上
_AUTH_FLOWS = {
    "fish": {
        "name": "水鱼",
        "authorize_url": FISH_AUTHORIZE_URL,
        "client_id": FISH_CLIENT_ID,
        "scope": FISH_SCOPE,
        "exchange": exchange_fish_token,
        "save": save_fish_token,
    },
    "lxns": {
        "name": "落雪",
        "authorize_url": LXNS_AUTHORIZE_URL,
        "client_id": LXNS_CLIENT_ID,
        "scope": LXNS_SCOPE,
        "exchange": exchange_lxns_token,
        "save": save_lxns_token,
    },
}

# 用户在授权页上拒绝时查分器回传的 error 值
_CALLBACK_ERRORS = {
    "access_denied": "oauth.cancel",
    "consent_required": "oauth.consent_required",
    "server_error": "oauth.server_error",
}

# 进程级运行时盒子：授权中间态与监听列表放这里而不放模块全局。若同一进程里
# 模块被以不同名字重复导入、或调用方热重载了本模块，模块级全局会清零，可旧的
# 监听线程还活着、还绑着 8599 —— 新实例再 bind 就是 WinError 10048，只能重启。
# 放在 sys 上，监听与结果才能跨过这次重载继续对接（锁与监听列表原地改，安全）。
_RUNTIME_KEY = "_chugen_oauth_login_runtime"
# 标注成 dict：_rt 是模块级变量，函数里读到的是它的**声明类型**而不是"守卫之后
# 必然非 None"这个事实——不标注的话下面多处 _rt["..."] 全判"None 不可下标"。
_rt: dict = getattr(sys, _RUNTIME_KEY, None) or {}
if not _rt:
    _rt = {"auth_lock": threading.Lock(), "servers": [], "pending": None, "result": None}
    setattr(sys, _RUNTIME_KEY, _rt)

_auth_lock = _rt["auth_lock"]
_callback_servers = _rt["servers"]    # 别名；只能原地 append，整体赋值会让盒子看不到

def _studio_save_url() -> str:
    port = str(os.environ.get("CHUGEN_PORT") or "8080").strip() or "8080"
    return f"http://127.0.0.1:{port}/save"


def _close_js() -> str:
    """回调页的自关脚本；若被浏览器拦截 window.close() 则直接跳回本机生成器 /save 页。"""
    target_url = json.dumps(_studio_save_url(), ensure_ascii=False)
    return (
        "try{if(window.opener){window.opener.focus();}}catch(e){}"
        "window.close();"
        "setTimeout(function(){window.location.href=" + target_url + ";},200);"
    )


def _close_label() -> str:
    return i18n.t("oauth.close_label")


def _page(title, text, action=None):
    """
    回调提示页。标题、文案、按钮全部是本模块写死的字符串，不反射任何查询参数。

    action 给出时渲染一个自关按钮：先把生成器那个标签页带回前台，再关掉本页。
    浏览器只允许关闭「由脚本以用户手势打开」的标签页，所以授权入口必须走浮窗里的
    window.open（带 rel="noreferrer" 的普通链接按钮，那样既关不掉也拿不到 opener）；
    仍被拦下时 300 毫秒后换成 fallback 文案，让用户知道得手动关。
    """
    from core import settings_ops

    try:
        theme_mode = str((settings_ops.load_ui_prefs() or {}).get("theme_mode") or "auto")
    except Exception:
        theme_mode = "auto"

    dark_rules = (
        "body{background:#0f1117;color:#e6edf3}"
        "p{color:#8b949e}"
        "button{background:#238636}button:hover{background:#2ea043}"
    )
    if theme_mode == "dark":
        theme_css = dark_rules
    elif theme_mode == "light":
        theme_css = ""
    else:
        theme_css = f"@media(prefers-color-scheme:dark){{{dark_rules}}}"

    return (
        "<!doctype html><meta charset='utf-8'>"
        "<meta name='color-scheme' content='dark light'>"
        f"<title>{title}</title>"
        "<style>body{font:16px/1.8 system-ui,-apple-system,'Microsoft YaHei',sans-serif;"
        "margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;"
        "justify-content:center;gap:1.1em;background:#f6f8fa;color:#1f2328;text-align:center}"
        "h1{font-size:1.3em;margin:0}p{margin:0;color:#57606a;max-width:30em}"
        "button{font:inherit;padding:.5em 1.4em;border:0;border-radius:.4em;background:#1f883d;"
        f"color:#fff;cursor:pointer}}button:hover{{background:#1a7f37}}{theme_css}</style>"
        f"<h1>{title}</h1>\n<p id='hint'>{text}</p>"
        + (f"<button onclick=\"{_close_js()}\">{action}</button>" if action else "")
    )


class _CallbackHandler(BaseHTTPRequestHandler):
    """接收回调；换票在本线程内同步完成，结果留给界面轮询"""

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.endswith("favicon.ico"):
            self.send_response(204)
            self.end_headers()
            return
        status, html = _handle_callback(parse_qs(parsed.query, keep_blank_values=True))
        self._respond(status, html)

    def _respond(self, status, html):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    # 参数名照基类写（http.server 里就叫 format，位置传参）：写成 *args 会被判成
    # "重写与基类签名不兼容"。这里收到什么都是丢弃 —— 默认日志会把整条回调 URL
    # 打出来，里面就带着授权码。
    def log_message(self, format, *args):
        pass


class _IPv4CallbackServer(ThreadingHTTPServer):
    address_family = socket.AF_INET
    daemon_threads = True
    # 绝不能开 SO_REUSEADDR：Windows 下它允许第二个进程绑同一个端口并抢走后续连接，
    # 回调就会落进另一个生成器实例里（界面等不到结果，令牌还写到别人那边）
    allow_reuse_address = False


class _IPv6CallbackServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = False


def _port_holder_hint():
    """端口绑不上时判断是谁在听：能按我们的特征回 204 的，就是另一个生成器实例"""
    try:
        # 显式空 ProxyHandler：本地回环探测不能走用户配置的系统代理
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(
            f"http://127.0.0.1:{OAUTH_CALLBACK_PORT}/favicon.ico")
        with opener.open(request, timeout=1) as response:
            if response.status == 204:
                return i18n.t("oauth.port_self")
    except Exception:
        pass
    return i18n.t("oauth.port_other")


def _ensure_callback_server():
    """惰性启动回环监听，返回错误说明（None 表示已就绪）"""
    with _auth_lock:
        if _callback_servers:
            return None
        # 浏览器可能把 localhost 解析成 ::1，也可能解析成 127.0.0.1，两个都要监听；
        # 但不能绑双栈通配地址（那会把局域网来的连接一起收下），所以分别绑两个回环地址
        started, failures = [], []
        for server_cls, host in ((_IPv4CallbackServer, "127.0.0.1"), (_IPv6CallbackServer, "::1")):
            try:
                srv = server_cls((host, OAUTH_CALLBACK_PORT), _CallbackHandler)
            except OSError as e:
                failures.append(f"{host}: {e}")
                continue
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            started.append(srv)
        if not started:
            print(f"[OAuth] 回环监听启动失败: {failures}")
            return i18n.t("oauth.port_unavailable", port=OAUTH_CALLBACK_PORT,
                          reason=_port_holder_hint())
        _callback_servers.extend(started)   # 必须原地改，赋值会让盒子与实际脱节
        if failures:
            print(f"[OAuth] 回环监听只启动了一部分: {failures}")
        return None


def _handle_callback(query):
    """回调线程入口：核对 state → 换票落盘 → 决定给小标签页看什么"""
    state = query.get("state", [None])[0]
    with _auth_lock:
        pending = _rt["pending"]
        if not pending or pending["state"] != state or \
                time.time() - pending["created_at"] > OAUTH_WAIT_SECONDS:
            # state 对不上：过期的重放，或有人往这个端口乱发请求
            return 400, _page(i18n.t("oauth.invalid_state_title"),
                              i18n.t("oauth.invalid_state_body"),
                              _close_label())
        _rt["pending"] = None
        server, verifier = pending["server"], pending["verifier"]
    name = _AUTH_FLOWS[server]["name"]

    error = query.get("error", [None])[0]
    if error:
        message = i18n.t(_CALLBACK_ERRORS.get(error, "oauth.incomplete"))
        with _auth_lock:
            _rt["result"] = {"server": server, "ok": False, "message": message}
        return 200, _page(
            i18n.t("oauth.failed_title", name=name),
            message + "\n" + i18n.t("oauth.retry_body"), _close_label())

    code = query.get("code", [None])[0]
    if not code:
        message = i18n.t("oauth.no_code")
        with _auth_lock:
            _rt["result"] = {"server": server, "ok": False, "message": message}
        return 400, _page(i18n.t("oauth.failed_title", name=name),
                          i18n.t("oauth.no_code_body"), _close_label())

    flow = _AUTH_FLOWS[server]
    try:
        flow["save"](flow["exchange"](code, verifier))
    except Exception as e:
        # 细节只打到控制台（本项目一贯如此）：异常文本里只有令牌端点 URL，不含授权码
        print(f"[OAuth] {name} 换取令牌失败: {e}\n"
              f"        若为 400/invalid_client，请联系开发者确认控制台登记的回调地址是 {OAUTH_REDIRECT_URI}")
        message = i18n.t("oauth.exchange_failed")
        with _auth_lock:
            _rt["result"] = {"server": server, "ok": False, "message": message}
        return 200, _page(i18n.t("oauth.failed_title", name=name),
                          i18n.t("oauth.exchange_failed_body"),
                          _close_label())

    message = i18n.t("oauth.success_message", name=name)
    with _auth_lock:
        _rt["result"] = {"server": server, "ok": True, "message": message}
    return 200, _page(i18n.t("oauth.success_title", name=name),
                      i18n.t("oauth.success_body"), _close_label())


def begin_auth(server):
    """
    发起一次授权：起监听、生成 PKCE 参数、记下待核对的 state，把授权链接交给调用方打开。
    回调到达后由监听线程完成换票与落盘，界面用 pop_auth_result 取结果。

    Args:
        server: "fish" 或 "lxns"

    Returns:
        (auth_url, None) 或 (None, 错误说明)
    """
    flow = _AUTH_FLOWS[server]
    if not str(flow.get("client_id") or "").strip():
        return None, f"{flow['name']} OAuth 功能暫停使用（尚未設定 client_id）"

    error = _ensure_callback_server()
    if error:
        return None, error

    verifier = generate_code_verifier()
    state = secrets.token_urlsafe(16)
    params = {
        "response_type": "code",
        "client_id": flow["client_id"],
        "redirect_uri": OAUTH_REDIRECT_URI,
        "scope": flow["scope"],
        "state": state,
        "code_challenge": generate_code_challenge(verifier),
        "code_challenge_method": "S256",
    }
    with _auth_lock:
        _rt["pending"] = {"server": server, "state": state, "verifier": verifier,
                          "created_at": time.time()}
        _rt["result"] = None
    return f"{flow['authorize_url']}?{urlencode(params)}", None


def pop_auth_result(server):
    """
    取走该查分器的授权结果（取走即清空），供界面轮询。

    Returns:
        None 表示仍在等待；否则 {"ok": bool, "message": str}。
        等待超过 OAUTH_WAIT_SECONDS 直接返回超时结果，免得界面无限转圈。
    """
    with _auth_lock:
        if _rt["result"] and _rt["result"]["server"] == server:
            result, _rt["result"] = _rt["result"], None
            return result
        pending = _rt["pending"]
        if pending and pending["server"] == server and \
                time.time() - pending["created_at"] > OAUTH_WAIT_SECONDS:
            _rt["pending"] = None
            return {"server": server, "ok": False, "message": i18n.t("oauth.timeout")}
    return None
