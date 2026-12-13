"""n3_relay.py — 把眼镜的单客户端流（TCP 5573）转成本地 MPEG-TS（UDP/HTTP/RTSP），供 OBS 取用

为什么需要它：
    眼镜上的 mod 是**单客户端**的：一次只服务一个连接，且客户端断开后 listener 可能消失。
    直接把 OBS 指向 192.168.60.2:5573 会互相抢连接、OBS 重连时还连不上 → 黑屏/定格。
    本脚本独占设备连接，再用 ffmpeg 转成本地地址，OBS 用「媒体源」拉即可
    （可断线重连、可多客户端）。

链路：
    眼镜 5573 (H.264) -> n3_relay.py（对齐 SPS）-> ffmpeg -c copy -> 本地 MPEG-TS -> OBS

用法：
    python n3_relay.py                     # 默认 udp://127.0.0.1:5000?pkt_size=1316（最稳）
    python n3_relay.py --port 8555
    python n3_relay.py --listen-url rtsp://127.0.0.1:8554/live   # 低延迟首选（视 ffmpeg 构建）
    python n3_relay.py --print-url         # 只打印 URL（给脚本用）

OBS 里：来源 → 媒体源 → 取消“本地文件” → 输入打印出来的地址
       （UDP 时输入格式选 mpegts；RTSP 时留空即可）

可移植性：ffmpeg 按 N3_FFMPEG → PATH → 仓库内 → 常见安装位置自动探测；
          断流重布防用当前解释器绝对路径，不依赖 cwd 与 PATH 里的 python。

退出码：3 设备连不上；4 ffmpeg 起不来。
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import n3env  # noqa: E402  （同目录共享模块：ffmpeg 探测 / 便携命令 / UTF-8）

HOST = n3env.DEFAULT_HOST
PORT = n3env.DEFAULT_STREAM_PORT

RNDIS_RESET = n3env.default_rndis_cmd(HOST)


def find_ffmpeg(explicit: str = "") -> str | None:
    return n3env.find_ffmpeg(explicit)


class Relay:
    def __init__(self, ff: str, host: str, port: int, listen: str,
                 rearm_cmd: str, bitrate: int, rndis_cmd: str = "", tee_port: int = 0):
        self.ff = ff
        self.host, self.port = host, port
        self.listen = listen
        self.rearm_cmd = rearm_cmd
        self.bitrate = bitrate
        self.rndis_cmd = rndis_cmd
        self.tee_port = tee_port
        self.sock: socket.socket | None = None
        self.proc: subprocess.Popen | None = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.stats = {"connects": 0, "rearms": 0, "clients": 0, "bytes": 0}
        self.need_resync = True
        self.fails = 0
        self._sec = bytearray()          # 最近 1 秒的字节，用于冻结检测
        self._last_hash = None
        self._same_since = 0.0
        self._frozen_warned = False

    # ---------- 设备连接 ----------
    def _connect(self) -> bool:
        for _ in range(3):
            if self.stop.is_set():
                return False
            try:
                s = socket.create_connection((self.host, self.port), timeout=5)
                s.settimeout(5)
                self.sock = s
                self.stats["connects"] += 1
                self.need_resync = True
                print(f"[relay] 已连上设备 {self.host}:{self.port}", flush=True)
                return True
            except OSError:
                time.sleep(1.0)
        return False

    def _rndis_reset(self) -> None:
        if not self.rndis_cmd:
            return
        print("[relay] 先做 RNDIS 轻量复位（~2 s）", file=sys.stderr, flush=True)
        try:
            subprocess.run(self.rndis_cmd, shell=True, timeout=90, cwd=n3env.ROOT)
        except Exception as exc:  # noqa: BLE001
            print(f"[relay] RNDIS 复位失败：{exc}", file=sys.stderr, flush=True)

    def _rearm(self) -> None:
        if not self.rearm_cmd:
            return
        self.stats["rearms"] += 1
        print(f"[relay] 连续失败，执行重布防：{self.rearm_cmd}", file=sys.stderr, flush=True)
        try:
            subprocess.run(self.rearm_cmd, shell=True, timeout=180, cwd=n3env.ROOT)
        except Exception as exc:  # noqa: BLE001
            print(f"[relay] 重布防失败：{exc}", file=sys.stderr, flush=True)

    # ---------- ffmpeg ----------
    def _spawn_ffmpeg(self) -> bool:
        out = self.listen
        if out.startswith("udp://") and self.tee_port:
            t2 = f"udp://127.0.0.1:{self.tee_port}?pkt_size=1316"
            cmd = [self.ff, "-hide_banner", "-loglevel", "error",
                   "-f", "h264", "-i", "pipe:0",
                   "-c", "copy", "-bsf:v", "dump_extra=freq=keyframe",
                   "-f", "mpegts", "-mpegts_flags", "+resend_headers", "-flush_packets", "1", out,
                   "-f", "mpegts", "-mpegts_flags", "+resend_headers", "-flush_packets", "1", t2]
        elif out.startswith("udp://"):
            cmd = [self.ff, "-hide_banner", "-loglevel", "error",
                   "-f", "h264", "-i", "pipe:0",
                   "-c", "copy", "-bsf:v", "dump_extra=freq=keyframe",
                   "-f", "mpegts",
                   "-mpegts_flags", "+resend_headers", "-flush_packets", "1", out]
        elif out.startswith("http://") or out.startswith("https://"):
            url = out.split("://", 1)[1]
            cmd = [self.ff, "-hide_banner", "-loglevel", "error",
                   "-f", "h264", "-i", "pipe:0",
                   "-c", "copy", "-bsf:v", "dump_extra=freq=keyframe",
                   "-f", "mpegts", "-listen", "1", out]
        else:
            cmd = [self.ff, "-hide_banner", "-loglevel", "error",
                   "-f", "h264", "-i", "pipe:0",
                   "-c", "copy", "-f", "rtsp", "-rtsp_flags", "listen", out]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                         stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, bufsize=0)
        except Exception as exc:  # noqa: BLE001
            print(f"[relay] ffmpeg 启动失败：{exc}", file=sys.stderr, flush=True)
            return False
        self.need_resync = True
        print(f"[relay] 输出：{self.listen}（OBS 媒体源填这个地址）", flush=True)
        return True

    def _pump(self) -> None:
        """设备 socket -> ffmpeg stdin，带 SPS 对齐与短写处理。"""
        carry = b""
        while not self.stop.is_set():
            if self.sock is None:
                if not self._connect():
                    self.fails += 1
                    if self.fails >= 2:
                        self._rndis_reset()
                        time.sleep(1)
                        if self.fails >= 4:
                            self._rearm()
                            self.fails = 0
                    continue
            try:
                d = self.sock.recv(65536)
                if not d:
                    raise ConnectionError("eof")
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                self._drop_sock()
                continue
            self.stats["bytes"] += len(d)
            if len(self._sec) < 8_000_000:
                self._sec += d
            if self.need_resync:
                carry += d
                i = carry.find(b"\x00\x00\x00\x01\x67")
                if i < 0:
                    i = carry.find(b"\x00\x00\x01\x67")
                if i < 0:
                    carry = carry[-4:]
                    continue
                d = carry[i:]
                carry = b""
                self.need_resync = False
            proc = self.proc
            if not proc or not proc.stdin or proc.poll() is not None:
                continue
            try:
                mv = memoryview(d)
                while mv:
                    n = proc.stdin.write(mv)
                    if not n:
                        break
                    mv = mv[n:]
                proc.stdin.flush()
                self.fails = 0
            except (BrokenPipeError, OSError):
                self._drop_ffmpeg()

    def _drop_sock(self) -> None:
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None

    def _drop_ffmpeg(self) -> None:
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> int:
        if not self._spawn_ffmpeg():
            return 4
        if not self._connect():
            print("[relay] 连不上设备 5573：先跑 python n3_start.py", file=sys.stderr)
            return 3
        def _safe():
            try:
                self._pump()
            except Exception as exc:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                print(f"[relay] pump 异常退出：{exc}", file=sys.stderr, flush=True)
        threading.Thread(target=_safe, daemon=True).start()
        last = time.time()
        base = last
        try:
            while not self.stop.is_set():
                time.sleep(1.0)
                # ffmpeg 退出（OBS 断开）→ 重新起，继续喂同一个设备连接
                if self.proc and self.proc.poll() is not None:
                    self.stats["clients"] += 1
                    self._spawn_ffmpeg()
                # ---- 冻结检测：每秒字节摘要连续相同 -> 源疑似冻结 ----
                import hashlib as _hl
                if self._sec:
                    h = _hl.blake2b(bytes(self._sec), digest_size=8).hexdigest()
                    self._sec = bytearray()
                    now = time.time()
                    if h != self._last_hash:
                        self._last_hash, self._same_since, self._frozen_warned = h, now, False
                    elif not self._frozen_warned and now - self._same_since >= 5:
                        print("[relay] [FROZEN] 连续 5 s 字节完全相同 —— 图传源疑似断开"
                              "（Air Unit 过热/掉线），不是链路断了", file=sys.stderr, flush=True)
                        self._frozen_warned = True

                if self.stats["bytes"] == 0 and time.time() - last >= 10:
                    print("[relay] 已连上设备但 10 s 无任何字节 —— 编码器没有帧，"
                          "多半是 Air Unit 掉线/过热（眼镜屏幕会显示图传断开）",
                          file=sys.stderr, flush=True)
                if time.time() - last >= 10:
                    mbps = self.stats["bytes"] * 8 / (time.time() - base) / 1e6
                    print(f"[relay] in {mbps:6.1f} Mbps  connects:{self.stats['connects']} "
                          f"rearms:{self.stats['rearms']} rtsp-restarts:{self.stats['clients']}",
                          flush=True)
                    last = time.time()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop.set()
            self._drop_ffmpeg()
            self._drop_sock()
        return 0


def main() -> int:
    n3env.setup_console()
    ap = argparse.ArgumentParser(description="N3 5573 → 本地 MPEG-TS 中继（给 OBS 用）")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--listen-url", default="udp://127.0.0.1:5000?pkt_size=1316",
                    help="输出地址：udp://（默认，最稳）/ http://（ffmpeg -listen 1）/ rtsp://")
    ap.add_argument("--ffmpeg", default="")
    ap.add_argument("--bitrate", type=int, default=20, help="重布防时使用的 Mbps")
    ap.add_argument("--no-rearm", action="store_true", help="断流时不自动重布防")
    ap.add_argument("--tee-port", type=int, default=0,
                    help="额外复制一路到 127.0.0.1:<端口>（供分析/第二个消费者）")
    ap.add_argument("--print-url", action="store_true")
    args = ap.parse_args()

    if args.print_url:
        print(args.listen_url)
        return 0

    ff = find_ffmpeg(args.ffmpeg)
    if not ff:
        print("[relay] 找不到 ffmpeg（--ffmpeg 指定、设 N3_FFMPEG，或 winget install Gyan.FFmpeg）",
              file=sys.stderr)
        return 4
    rearm = "" if args.no_rearm else n3env.default_rearm_cmd(args.bitrate)
    rndis = "" if args.no_rearm else RNDIS_RESET
    return Relay(ff, args.host, args.port, args.listen_url, rearm, args.bitrate,
                 rndis, args.tee_port).run()


if __name__ == "__main__":
    sys.exit(main())
