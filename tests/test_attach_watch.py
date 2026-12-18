#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动挂载单测：plist 配置、进程筛选、启动时间解析、重试/清理逻辑与最小 WebSocket 帧。"""
import base64
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins", "zcode-token-monitor"))
import attach  # noqa: E402
import remote  # noqa: E402
import watch  # noqa: E402


class WatchPlistTest(unittest.TestCase):
    def test_plist_contents(self):
        data = watch.build_plist("/usr/bin/python3", "/tmp/watch.py")
        self.assertEqual(data["Label"], "ai.tokmon.attach")
        self.assertEqual(data["ProgramArguments"], ["/usr/bin/python3", "/tmp/watch.py"])
        self.assertTrue(data["RunAtLoad"])
        self.assertTrue(data["KeepAlive"])
        self.assertNotIn("WatchPaths", data)  # 不监听/不改动 app.asar

    def test_python_exe_prefers_runtime_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.json")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write('{"python_path": "/usr/bin/python3"}')
            with mock.patch.object(watch, "HERE", tmp):
                self.assertEqual(watch.python_exe(), "/usr/bin/python3")

    def test_sync_runtime_copies_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "runtime")
            os.makedirs(src)
            for name in watch.RUNTIME_FILES:
                with open(os.path.join(src, name), "w", encoding="utf-8") as f:
                    f.write("# " + name + "\n")
            with mock.patch.object(watch, "HERE", src), \
                    mock.patch.object(watch, "RUNTIME_DIR", dst), \
                    mock.patch.object(watch, "LOG_PATH", os.path.join(tmp, "watch.log")):
                ok, script, changed = watch.sync_runtime()
                self.assertTrue(ok)
                self.assertEqual(script, os.path.join(dst, "watch.py"))
                self.assertEqual(set(changed), set(watch.RUNTIME_FILES))
                # 第二次无变化：幂等，不重复重写
                ok, _, changed2 = watch.sync_runtime()
                self.assertTrue(ok)
                self.assertEqual(changed2, [])
                # 缺文件时报错且不写半成品
                os.unlink(os.path.join(src, "attach.py"))
                ok, _, changed3 = watch.sync_runtime()
                self.assertFalse(ok)
                self.assertEqual(changed3, ["missing:attach.py"])


class WatchParsingTest(unittest.TestCase):
    def test_main_exe_re(self):
        self.assertIsNotNone(watch.MAIN_EXE.search("/Applications/ZCode.app/Contents/MacOS/ZCode"))
        self.assertIsNotNone(watch.MAIN_EXE.search("/Volumes/ZCode 4.2.1-arm64/ZCode.app/Contents/MacOS/ZCode"))
        self.assertIsNone(watch.MAIN_EXE.search(
            "/Applications/ZCode.app/Contents/Frameworks/ZCode Helper.app/Contents/MacOS/ZCode Helper"))
        self.assertIsNone(watch.MAIN_EXE.search("/usr/bin/python3"))

    def test_start_epoch_formats(self):
        self.assertIsNotNone(watch.start_epoch("Wed Dec 16 13:59:14 2026"))
        self.assertIsNotNone(watch.start_epoch("Tue Dec  8 14:30:33 2026"))
        self.assertIsNone(watch.start_epoch("not a date"))

    def test_zcode_mains_filters_ps_output(self):
        ps_out = (
            "  100     1 Wed Dec 16 13:59:14 2026 ZCode\n"
            "  101   100 Wed Dec 16 13:59:21 2026 /Applications/ZCode.app/Contents/Frameworks/ZCode Helper\n"
            "  102     1 Wed Dec 16 13:59:21 2026 /usr/bin/crashpad_handler\n"
        )
        proc = type("P", (), {"stdout": ps_out})()
        with mock.patch.object(watch.subprocess, "run", return_value=proc):
            self.assertEqual(watch.zcode_mains(), {100: "Wed Dec 16 13:59:14 2026"})


class WatchTickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.tmp.name, "attached.json")
        self.stamp = "Wed Dec 16 13:59:14 2026"
        patchers = [
            mock.patch.object(watch, "STATE_PATH", self.state_path),
            mock.patch.object(watch, "LOG_PATH", os.path.join(self.tmp.name, "watch.log")),
            mock.patch.object(watch, "zcode_mains", return_value={100: self.stamp}),
            mock.patch.object(watch, "start_epoch", return_value=0.0),
        ]
        self.attach = mock.Mock(return_value=(True, "ok"))
        patchers.append(mock.patch.object(watch, "attach_pid", self.attach))
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_fresh_process_attached_once_and_saved(self):
        state = {}
        watch.tick(state)
        self.attach.assert_called_once_with(100, self.stamp)
        self.assertTrue(state["100"]["ok"])
        with open(self.state_path, encoding="utf-8") as f:
            self.assertTrue(json.load(f)["100"]["ok"])
        watch.tick(state)  # 已挂上：不再重复发信号
        self.attach.assert_called_once()

    def test_dead_pid_pruned_to_disk(self):
        state = {"999": {"start": self.stamp, "ok": False, "tries": 1}}
        watch.tick(state)
        self.assertNotIn("999", state)
        with open(self.state_path, encoding="utf-8") as f:
            self.assertNotIn("999", json.load(f))

    def test_give_up_after_max_tries(self):
        self.attach.return_value = (False, "port busy")
        state = {}
        for _ in range(watch.MAX_TRIES + 2):
            watch.tick(state)
        self.assertEqual(self.attach.call_count, watch.MAX_TRIES)
        self.assertFalse(state["100"]["ok"])
        self.assertEqual(state["100"]["tries"], watch.MAX_TRIES)

    def test_settle_window_waits(self):
        import time
        with mock.patch.object(watch, "start_epoch", return_value=time.time()):
            watch.tick({})
        self.attach.assert_not_called()


class FakeSock(object):
    """内存 socket：记录客户端发出的帧，预置服务端帧供 recv 读取。"""

    def __init__(self, incoming=b""):
        self.incoming = incoming
        self.sent = b""

    def sendall(self, data):
        self.sent += data

    def recv(self, n):
        out, self.incoming = self.incoming[:n], self.incoming[n:]
        return out


def server_frame(text, opcode=1, fin=True):
    data = text.encode("utf-8") if isinstance(text, str) else text
    n = len(data)
    b1 = (0x80 if fin else 0) | opcode
    if n < 126:
        hdr = struct.pack("!BB", b1, n)
    elif n < 65536:
        hdr = struct.pack("!BBH", b1, 126, n)
    else:
        hdr = struct.pack("!BBQ", b1, 127, n)
    return hdr + data


class WebSocketTest(unittest.TestCase):
    def test_client_send_is_masked(self):
        sock = FakeSock()
        ws = attach.WS.__new__(attach.WS)
        ws.sock = sock
        ws.buf = b""
        with mock.patch.object(attach.os, "urandom", return_value=b"\x01\x02\x03\x04"):
            ws.send("hello")
        self.assertEqual(sock.sent[0], 0x81)               # FIN + text
        self.assertEqual(sock.sent[1], 0x80 | 5)           # MASK + len
        mask = b"\x01\x02\x03\x04"
        self.assertEqual(sock.sent[2:6], mask)
        masked = sock.sent[6:]
        self.assertEqual(bytes(b ^ mask[i % 4] for i, b in enumerate(masked)), b"hello")

    def test_recv_text_ping_and_fragmentation(self):
        # 分片 "hel" + "lo"，中间夹一个 ping：recv 应自动回 pong 并拼出 "hello"
        stream = (
            server_frame("hel", fin=False)
            + server_frame(b"\x01\x02", opcode=9)
            + server_frame("lo", fin=True)
        )
        sock = FakeSock(stream)
        ws = attach.WS.__new__(attach.WS)
        ws.sock = sock
        ws.buf = b""
        self.assertEqual(ws.recv(), "hello")
        self.assertEqual(sock.sent, struct.pack("!BB", 0x8A, 2) + b"\x01\x02")


class RemoteBackoffTest(unittest.TestCase):
    def test_exponential_backoff_capped(self):
        self.assertEqual(remote.neg_backoff(1, 60), 5)
        self.assertEqual(remote.neg_backoff(2, 60), 10)
        self.assertEqual(remote.neg_backoff(3, 60), 20)
        self.assertEqual(remote.neg_backoff(4, 60), 40)
        self.assertEqual(remote.neg_backoff(5, 60), 60)
        self.assertEqual(remote.neg_backoff(99, 60), 60)


if __name__ == "__main__":
    unittest.main(verbosity=2)
