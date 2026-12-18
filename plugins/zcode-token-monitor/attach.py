#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tokmon attach —— 不改动 ZCode.app，把悬浮条主进程挂进 ZCode。

ZCode（Electron）的主进程调试接口有两种打开方式：带 --inspect=<addr:port> 启动，
或对已运行的进程发 SIGUSR1（固定监听 127.0.0.1:9229）。本脚本连上这个接口，让主进程
require 运行时目录里的 inject-main.cjs，然后让主进程把调试接口关掉。
只做这一件事；找进程、发信号由 watch.py 负责。零依赖（Python 3.8+）。

用法：attach.py [--port 9229] [--timeout 20]   （要求调试接口已经打开）
退出码：0 = 已挂上；2 = 调试接口不可达；1 = 其它失败
"""
import argparse
import base64
import json
import os
import socket
import struct
import sys
import time
from urllib.request import urlopen

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_FILES = ("inject-main.cjs", "overlay.js", "agent.py", "config.py", "remote.py")


def log(msg):
    sys.stderr.write("[tokmon-attach] %s\n" % msg)


class WS(object):
    """最小 WebSocket 客户端（RFC 6455，仅本地回环上的调试协议用）。"""

    def __init__(self, url, timeout=10):
        if not url.startswith("ws://"):
            raise ValueError("unsupported websocket url: %s" % url)
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        self.sock.sendall((
            "GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key)
        ).encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("websocket handshake closed")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise OSError("websocket handshake failed: %r" % head[:120])
        self.buf = rest

    def _recv(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text):
        data = text.encode("utf-8")
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x81, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x81, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
        self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        """一条完整文本消息；处理分片、ping、pong、close。"""
        parts = []
        while True:
            b1, b2 = self._recv(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._recv(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._recv(8))[0]
            mask = self._recv(4) if b2 & 0x80 else None
            payload = self._recv(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if op == 8:
                raise OSError("websocket closed by peer")
            if op == 9:                      # ping → pong
                self.sock.sendall(struct.pack("!BB", 0x8A, len(payload)) + payload)
                continue
            if op == 10:
                continue
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def ws_url(port, timeout):
    """等调试接口出现，返回它的 websocket 地址；超时抛 OSError。"""
    deadline = time.time() + timeout
    last = "no target"
    while time.time() < deadline:
        try:
            with urlopen("http://127.0.0.1:%d/json/list" % port, timeout=2) as r:
                for t in json.loads(r.read().decode("utf-8")):
                    if t.get("webSocketDebuggerUrl"):
                        return t["webSocketDebuggerUrl"]
            last = "no target"
        except Exception as e:  # noqa: BLE001
            last = str(e)
        time.sleep(0.25)
    raise OSError("inspector endpoint not reachable on 127.0.0.1:%d (%s)" % (port, last))


def call(ws, mid, method, params):
    ws.send(json.dumps({"id": mid, "method": method, "params": params}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == mid:
            return msg


def evaluate(ws, mid, expression):
    res = call(ws, mid, "Runtime.evaluate", {"expression": expression, "returnByValue": True})
    if "error" in res:
        raise RuntimeError("CDP error: %s" % res["error"])
    r = res.get("result") or {}
    if r.get("exceptionDetails"):
        raise RuntimeError("evaluate threw: %s" % (
            (r["exceptionDetails"].get("exception") or {}).get("description")
            or r["exceptionDetails"].get("text")))
    return (r.get("result") or {}).get("value")


# 在主进程的全局作用域里拿到一个 CJS 的 require（入口是 ESM 时全局没有 require）。
REQ = ("var M=process.getBuiltinModule('module');"
       "var r=(typeof require==='function')?require:"
       "(process.mainModule?process.mainModule.require:null)||M.createRequire(process.execPath+'/');")
LOAD = ("(function(){%s try{r(%s);return 'ok'}catch(e){return 'err: '+((e&&(e.stack||e.message))||e)}})()"
        % (REQ, json.dumps(os.path.join(HERE, "inject-main.cjs"))))
# 稍后再关：inspector.close() 会等连接都断开才返回，不能在这次求值里同步调用。
CLOSE = ("(function(){var i=process.getBuiltinModule('inspector');"
         "setTimeout(function(){try{i.close()}catch(e){}},300);return 'closing'})()")

# 运行中挂载时，窗口加载那一刻的「当前会话」上报（zcode:sync-active-task-session）早已发过，
# 插件的主进程侧不知道该查哪个会话。这里从页面里读出会话 id，直接调用插件自己注册的那个
# 监听函数补上这一步——只调它自己（按源码里的日志字样认），不碰 ZCode 原有的处理。
# 悬浮条刚挂上时可能还没画出来：在页面里轮询等它出现（最多 SEED_WAIT_MS）再读。
SEED_WAIT_MS = 4000
SEED_SID_IN_PAGE = ("(function(){ return new Promise(function(done){ var t0=Date.now();"
                    "(function tick(){ var c=document.querySelector('.tokmon-root');"
                    "if (c) { for (var p=c; p && p!==document.body; p=p.parentElement) {"
                    "if (p.hasAttribute && p.hasAttribute('data-session-id')) return done(p.getAttribute('data-session-id')||''); } }"
                    "if (Date.now()-t0 > %d) return done(''); setTimeout(tick, 200); })(); }); })()" % SEED_WAIT_MS)
SEED = ("(function(){%s var E=r('electron'); var out=[]; var seed=null;"
        "E.ipcMain.rawListeners('zcode:sync-active-task-session').forEach(function(f){"
        "if (String(f).indexOf('sid update wc=') >= 0) seed=f;});"
        "if (!seed) return 'active session not seeded (plugin listener not found)';"
        "return Promise.all(E.BrowserWindow.getAllWindows().map(function(w){ var wc=w.webContents;"
        "return wc.executeJavaScript(%s).then(function(sid){"
        "if (/^[A-Za-z0-9_-]{1,255}$/.test(sid)) { seed({sender: wc}, sid); out.push(wc.id + ':' + sid.slice(0, 12)); }"
        "else out.push(wc.id + ':no-session'); },"
        "function(e){ out.push(wc.id + ':' + String(e).slice(0, 40)); });}))"
        ".then(function(){ return 'active session seeded (' + out.join(', ') + ')'; });})()"
        % (REQ, json.dumps(SEED_SID_IN_PAGE)))


def attach(url, wait_s=10):
    """挂上 inject-main.cjs、补报当前会话。返回 (ok, 说明)；连接层问题直接抛出。"""
    ws = WS(url)
    try:
        # Electron 的 JS 侧可能还没初始化完：拿不到就稍后再试
        deadline = time.time() + wait_s
        while True:
            out = evaluate(ws, 1, LOAD)
            if out == "ok" or time.time() > deadline:
                break
            time.sleep(0.3)
        if out != "ok":
            return False, "could not load inject-main.cjs: %s" % out
        seeded = ""
        try:
            res = call(ws, 2, "Runtime.evaluate",
                       {"expression": SEED, "returnByValue": True, "awaitPromise": True})
            r = res.get("result") or {}
            seeded = ((r.get("exceptionDetails") or {}).get("text")
                      or (r.get("result") or {}).get("value") or "")
        except (OSError, RuntimeError, ValueError) as e:
            seeded = "active session not seeded (%s)" % e
        return True, "inject-main.cjs loaded into ZCode main process; %s" % seeded
    finally:
        ws.close()


def close_inspector(url):
    """让主进程把调试接口关掉（单独一条连接，补报那步出问题也不会让接口一直开着）。"""
    try:
        ws = WS(url)
    except (OSError, ValueError):
        return False
    try:
        evaluate(ws, 1, CLOSE)
        return True
    except (OSError, RuntimeError, ValueError):
        return False
    finally:
        ws.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="把 tokmon 悬浮条主进程挂进已开启调试接口的 ZCode")
    ap.add_argument("--port", type=int, default=int(os.environ.get("TOKMON_INSPECT_PORT") or 9229))
    ap.add_argument("--timeout", type=float, default=float(os.environ.get("TOKMON_ATTACH_TIMEOUT") or 20))
    args = ap.parse_args(argv)

    missing = [f for f in RUNTIME_FILES if not os.path.isfile(os.path.join(HERE, f))]
    if missing:
        log("runtime files missing: %s" % ", ".join(missing))
        return 1
    try:
        url = ws_url(args.port, args.timeout)
    except (OSError, ValueError) as e:
        log(str(e))
        return 2
    ok, msg = False, ""
    try:
        ok, msg = attach(url)
    except (OSError, RuntimeError, ValueError) as e:
        msg = "attach failed: %s" % e
    if not close_inspector(url):
        msg += " (warning: could not confirm the debugger channel is closed)"
    log(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
