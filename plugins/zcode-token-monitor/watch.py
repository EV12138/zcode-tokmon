#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tokmon watch —— ZCode 每次启动后自动把悬浮条挂上去（不改动 ZCode.app）。

LaunchAgent（ai.tokmon.attach）常驻运行本脚本：每 2 秒找一次新启动的 ZCode 主进程，
发 SIGUSR1 让它临时开启主进程调试接口（仅 127.0.0.1:9229），交给 attach.py 把
inject-main.cjs 挂进主进程，挂完接口即关闭。

用法：
  watch.py            前台运行监听循环（LaunchAgent 调的就是这个）
  watch.py install    安装并加载 LaunchAgent
  watch.py uninstall  停止并卸载 LaunchAgent
  watch.py status     查看状态
日志：~/.zcode/token-monitor/watch.log
"""
import ctypes
import fcntl
import json
import os
import plistlib
import re
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import attach  # noqa: E402

LABEL = "ai.tokmon.attach"
PLIST = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
LAUNCH_LOG = os.path.join(HERE, "watch.launchd.log")
STATE_PATH = os.path.join(HERE, "attached.json")
LOCK_PATH = os.path.join(HERE, "watch.lock")
LOG_PATH = os.path.join(HERE, "watch.log")
PORT = 9229                 # Node 收到 SIGUSR1 后固定监听这个端口
POLL_S = 2
SETTLE_S = 6                # ZCode 启动后先等一会儿，等它的窗口建好再挂
MAX_TRIES = 3               # 同一个进程试这么多次还不行就放手，绝不反复发信号
MAIN_EXE = re.compile(r"/ZCode\.app/Contents/MacOS/ZCode$")


def log(msg):
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 262144:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def exe_path(pid):
    """进程的可执行文件真实路径（libproc），拿不到返回空串。"""
    try:
        buf = ctypes.create_string_buffer(4096)
        n = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(
            pid, buf, ctypes.c_uint32(len(buf)))
        return buf.value.decode("utf-8", "replace") if n > 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def zcode_mains():
    """{pid: 启动时刻字符串} —— 由 launchd 拉起的 ZCode 主进程（ppid=1、comm=ZCode）。"""
    out = {}
    try:
        text = subprocess.run(["ps", "-axo", "pid=,ppid=,lstart=,comm="], capture_output=True,
                              text=True, timeout=10).stdout
    except Exception as e:  # noqa: BLE001
        log("ps failed: %s" % e)
        return out
    for line in text.splitlines():
        parts = line.split(None, 7)
        if len(parts) < 8 or parts[1] != "1" or parts[7].strip() != "ZCode":
            continue
        out[int(parts[0])] = " ".join(parts[2:7])
    return out


def start_epoch(stamp):
    for fmt in ("%a %b %d %H:%M:%S %Y", "%b %d %H:%M:%S %Y"):
        try:
            return datetime.strptime(stamp, fmt).timestamp()
        except ValueError:
            continue
    return None


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state):
    try:
        with open(STATE_PATH + ".tmp", "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(STATE_PATH + ".tmp", STATE_PATH)
    except OSError:
        pass


def port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def attach_pid(pid, stamp):
    if not MAIN_EXE.search(exe_path(pid)):
        return False, "not a ZCode main executable, skipped"
    if not port_free(PORT):
        return False, "port %d is busy, skipped" % PORT
    try:
        os.kill(pid, signal.SIGUSR1)
    except OSError as e:
        return False, "SIGUSR1 failed: %s" % e
    url, ok, msg = None, False, ""
    try:
        url = attach.ws_url(PORT, 6)
        ok, msg = attach.attach(url)
    except (OSError, RuntimeError, ValueError) as e:
        ok, msg = False, str(e)
    if url and not attach.close_inspector(url):
        msg += " (warning: could not confirm the debugger channel is closed)"
    return ok, msg


def tick(state):
    now = time.time()
    mains = zcode_mains()
    changed = False
    for key in [k for k in state if not str(k).isdigit() or int(k) not in mains]:
        del state[key]                     # 进程没了就忘掉（pid 复用时启动时刻会变）
        changed = True
    for pid, stamp in mains.items():
        rec = state.get(str(pid)) or {}
        same = rec.get("start") == stamp
        if same and (rec.get("ok") or rec.get("tries", 0) >= MAX_TRIES):
            continue                       # 已挂上，或已经试够次数
        started = start_epoch(stamp)
        if started is not None and now - started < SETTLE_S:
            continue                       # 还在启动中，下一轮再看
        ok, msg = attach_pid(pid, stamp)
        log("pid %d (started %s): %s" % (pid, stamp, msg))
        state[str(pid)] = {"start": stamp, "ok": ok, "tries": (rec.get("tries", 0) + 1) if same else 1}
        changed = True
    if changed:
        save_state(state)


def run():
    lock = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0            # 已经有一个在跑
    log("watch started (pid %d)" % os.getpid())
    state = load_state()
    while True:
        try:
            tick(state)
        except Exception as e:  # noqa: BLE001
            log("tick error: %s" % e)
        time.sleep(POLL_S)


# ---------------------------------------------------------------- LaunchAgent

def python_exe():
    """优先用插件 config.json 里固化的解释器（与数据泵一致）。"""
    try:
        with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
            path = json.load(f).get("python_path")
        if path and os.path.isfile(path):
            return path
    except (OSError, ValueError, AttributeError):
        pass
    return sys.executable or "/usr/bin/python3"


def build_plist(python, script):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(python), str(script)],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": LAUNCH_LOG,
        "StandardErrorPath": LAUNCH_LOG,
    }


def _launchctl(*args):
    try:
        return subprocess.run(["launchctl"] + list(args), capture_output=True, text=True, timeout=15)
    except Exception as e:  # noqa: BLE001
        print("✗ launchctl %s 失败：%s" % (" ".join(args), e))
        return None


def loaded():
    r = _launchctl("print", "gui/%d/%s" % (os.getuid(), LABEL))
    return bool(r and r.returncode == 0)


RUNTIME_DIR = os.path.join(os.path.expanduser("~"), ".zcode", "token-monitor")
RUNTIME_FILES = ("agent.py", "overlay.js", "inject-main.cjs", "config.py", "remote.py",
                 "attach.py", "watch.py")


def sync_runtime():
    """把运行时文件同步到稳定的 ~/.zcode/token-monitor/（避免 LaunchAgent 指向会过期的插件缓存目录）。

    返回 (ok, 同步后的 watch.py 路径, 更新了的文件名列表)。
    """
    updated = []
    try:
        os.makedirs(RUNTIME_DIR, exist_ok=True)
        for name in RUNTIME_FILES:
            src = os.path.join(HERE, name)
            if not os.path.isfile(src):
                return False, "", ["missing:" + name]
            dst = os.path.join(RUNTIME_DIR, name)
            with open(src, "rb") as f:
                body = f.read()
            if not os.path.isfile(dst) or open(dst, "rb").read() != body:
                with open(dst + ".tmp", "wb") as f:
                    f.write(body)
                os.replace(dst + ".tmp", dst)
                updated.append(name)
    except OSError as e:
        log("sync_runtime failed: %s" % e)
        return False, "", updated
    return True, os.path.join(RUNTIME_DIR, "watch.py"), updated


def install():
    if sys.platform != "darwin":
        print("watch 仅支持 macOS")
        return 1
    ok, script_path, changed = sync_runtime()
    if not ok:
        print("✗ 运行时同步失败：%s" % (", ".join(changed) or "写入 ~/.zcode/token-monitor 失败"))
        return 1
    if changed:
        print("  [runtime] 已同步 %d 个文件 → %s（%s）" % (len(changed), RUNTIME_DIR, ", ".join(changed)))
    new_plist = build_plist(python_exe(), script_path)
    try:
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        old_plist = plistlib.loads(PLIST.read_bytes()) if PLIST.is_file() else None
        PLIST.write_bytes(plistlib.dumps(new_plist))
    except (OSError, ValueError) as e:
        print("✗ 写入 LaunchAgent 失败：%s" % e)
        return 1
    # 已加载且配置未变时不重新 bootstrap：那会杀掉正在运行的自己
    if loaded():
        if old_plist == new_plist:
            if set(changed) & {"watch.py", "attach.py"}:
                # 代理代码刚更新：延迟到 install 退出后重载，避免杀掉自己
                subprocess.Popen(
                    ["/bin/sh", "-c",
                     "sleep 1; /bin/launchctl kickstart -k gui/%d/%s >/dev/null 2>&1"
                     % (os.getuid(), LABEL)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)
                print("✓ 运行时代码已更新，自动挂载代理将在 1 秒后重载")
            else:
                print("✓ 自动挂载代理已在运行：%s" % PLIST)
            return 0
        _launchctl("bootout", "gui/%d/%s" % (os.getuid(), LABEL))
    rb = _launchctl("bootstrap", "gui/%d" % os.getuid(), PLIST)
    if rb is None or rb.returncode != 0:
        _launchctl("load", "-w", PLIST)
    _launchctl("enable", "gui/%d/%s" % (os.getuid(), LABEL))
    print("✓ 自动挂载代理已安装：%s" % PLIST)
    print("  ZCode 每次启动后几秒内自动挂上悬浮条（不改动 ZCode.app）")
    return 0


def uninstall():
    if sys.platform != "darwin":
        return 0
    _launchctl("bootout", "gui/%d/%s" % (os.getuid(), LABEL))
    _launchctl("unload", "-w", PLIST)
    try:
        PLIST.unlink()
        print("✓ 自动挂载代理已卸载：%s" % PLIST)
    except FileNotFoundError:
        print("✓ 自动挂载代理未安装")
    except OSError as e:
        print("✗ 删除 LaunchAgent 失败：%s" % e)
        return 1
    return 0


def status():
    print("自动挂载代理：%s" % ("已安装" if PLIST.is_file() else "未安装"))
    print("  plist: %s" % PLIST)
    print("  loaded: %s" % ("yes" if loaded() else "no"))
    for pid, stamp in sorted(zcode_mains().items()):
        rec = load_state().get(str(pid)) or {}
        print("  ZCode pid %d (started %s): %s" % (
            pid, stamp, "attached" if rec.get("ok") else "not attached"))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cmd = argv[0] if argv else "run"
    if cmd == "install":
        return install()
    if cmd in ("uninstall", "remove"):
        return uninstall()
    if cmd in ("status", "check"):
        return status()
    return run()


if __name__ == "__main__":
    sys.exit(main())
