#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""n3_start.py — DJI Goggles N3 一键启动：部署 mod → 重启 UI → 布防 → TCP 5573

用途
    一条命令把「眼镜刚插上、UI 是官方状态」推到「192.168.60.2:5573 在监听，
    画面可被 gstream_pull.py / n3_vcam.py 取走」。全程幂等，可反复执行。

前置
    * Windows + 64 位 Python；tools/ 下的 libusb0.dll + dji_usb.py 可用
      （`python doctor.py` 应 13 OK；DJI Assistant 2 不要占用 MI_04）；
    * 眼镜 fw 01.00.0900，PC 模式 USB 2ca3:0020，RNDIS 网段 192.168.60.1/24；
    * 眼镜自身录制 / 即录即回放必须关闭（第二个 vc8000e 会与它冲突）；
    * mod 源文件：优先 `third_party/e420z/payloads/`（回退 `third_party/e420z-upstream/`
      与旧的 `sources/e420z/...`），也可用环境变量 `N3_MOD_DIR` 指定；找不到时
      报错会列出全部候选路径。`n3mods.so` 约 35 KB，`n3encstream.so` 约 220 KB。

与文档的对应
    12-技术路径全解.md §3（blackbox RCE 拿 root）、§4.2（rndis0 复位）、
      §7（完整可复现步骤，本脚本按 7.1–7.5 顺序实现）；
    13-PC端推流与虚拟摄像头.md §9.2 待办 1（验收：冷启动 < 90 s、重复执行幂等）；
    logs/成功-1080p投屏-2026-12-09.md §2（已验证的部署顺序 / 踩坑清单）。

步骤（严格按序，每步幂等）
    1 体检枚举 libusb0 2ca3:0020        2 RNDIS 网络（socket 探 4444+备用端口）
    3 起 4444 root shell（run_rce）
      ↑ 3b 启动模式检查：bootmode=1（充电启动）直接拒绝，退出码 8
    4 mkdir -p /data/local/tmp          5 base64 分块传 mod → /blackbox
    6 部署到 /vendor（唯一可 exec 位置）
    7 停干净 UI（ctl.stop + kill -9）    8 布防（test.applv + marker，等 5573）
      ↑ 前一步会先做 Graph1 预检（录制占用 vc8000e 就拒绝，退出码 7）
      → 删锁 → 带 preload 单实例起 UI
    9 收尾打印（下一步 / 回滚 / 提醒）

幂等判断依据
    * /vendor/<name>.so 的 md5 == 本地源 md5 → 跳过传输与部署；
    * /blackbox/<name>.so 的 md5 一致 → 跳过 base64 上传；
    * /proc/<pid>/maps 含 /vendor/n3mods.so → 视为 UI 已带 mod，不重启 UI
      （5573 在监听时也按「已带 mod」处理）；
    * 5573 已在监听 + encstream_on 存在 + 码率文件一致 → 跳过布防。
    --force 忽略以上全部跳过判断（强制重传 / 重部署 / 重启 UI）。

踩坑备忘（都按 mods/h264/encstream.c 的真实状态机处理）
    * encstream_bitrate 里是 **bps**（< 5e6 会被钳到 5 Mbps），所以 --bitrate 60
      实际写 60000000；
    * mod 以「marker 出现」为 arm 边沿；启动 UI 前必须清掉 marker/lock/stat，
      否则新 UI 里的 mod 会在 init 阶段看到旧 marker 就提前 arm，而若 lock
      还残留（上次 UI 崩溃留下），worker 线程会打 "duplicate instance, exit"
      后**永久退出**，之后 touch marker 再也不会 arm —— 只能重启 UI；
    * 手工启动的 UI 必须 pidof 为空再启动，且启动后必须是**单实例**：一个 UI
      实例里两个 mod worker 抢 encstream_lock，输的线程退出；历史上出现过
      一次启动拉起两个 UI（下面 RCE 的坑）导致 5573 起不来；
    * **眼镜的录制/即录即回放必须关**：它会常驻占用 vc8000e（media-server
      Graph1，不存文件也在跑），再开第二个 vc8000e 会把 UI 崩在
      VC8000EVideoEnc::processBuffer。脚本会在重启 UI 前用 logcat
      （`OMXVC8000Enc` 的 `Graph1.*input count` 两次采样）预检并拒绝（退出码 7）；
      与上游一致：**读不到这一行就按“未占用”放行**（录制关掉后该行本来就不出现），
      可用 --skip-recorder-check 强制跳过；
    * dji_blackbox 的 RCE handler 会把注入 payload **执行两次**（--cmd），
      所以启动 UI 必须走 4444 root shell 单次执行，否则一次拉起两个 UI；
    * 手工 setsid 起的 UI 实际在 dji_services 域，4444 root shell 可以
      `kill -9`（这比等重启快得多，--arm-only / 断流自愈依赖这一点）。

5573 探测约定
    一律用设备侧 netstat 判断 LISTEN，**不要**用 socket connect 探测：mod 一次
    只服务一个 client 且不会主动踢掉半死连接，connect 后立刻 close 会留下
    ESTABLISHED 僵尸 client（Send-Q 持续涨），把真正的取流方 n3_vcam.py /
    gstream_pull.py 堵死。--arm-only --force 可清一次这种残局。

退出码
    0 成功；2 设备没枚举；3 网络或 shell/传输起不来；4 UI 无法用我们的环境
    重启（手工启动的 UI 杀不掉，必须人工重启眼镜）；5 mod 没加载；
    6 布防失败（5573 未监听）；7 眼镜的录制/即录即放占着 vc8000e（预检拒绝，
    设备状态未改变）；8 充电启动模式 bootmode=1（固件不启动 UI/媒体栈，
    要拔线按键开机）。1＝本地环境错误（如源文件缺失）。

用法
    python n3_start.py                         # 全流程（幂等）
    python n3_start.py --check                 # 只体检 + 打印计划，不改设备
    python n3_start.py --force                 # 强制重传/重部署/重启 UI
    python n3_start.py --bitrate 60            # 目标码率（Mbps，默认 40）
    python n3_start.py --no-restart-ui         # 不重启 UI，只布防
    python n3_start.py --arm-only              # 只重起 UI + 布防，不传文件
                                               # （n3_vcam.py --rearm-cmd 调它自愈）
    python n3_start.py --skip-recorder-check   # 跳过 Graph1 预检（默认为安全而检查）
    python n3_start.py --mode videoout         # B 方案兜底：读已编码流 → TCP 5571
                                               # （10 Mbps，可与眼镜录制共存）
    python n3_start.py --arm-then-liveview     # A 实验：先占 reader 再起 liveview
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import os
import re
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import n3env  # noqa: E402  （同目录共享模块：便携路径/外部工具/mod 载荷解析）

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

HOST = n3env.DEFAULT_HOST
SHELL_PORT = n3env.DEFAULT_SHELL_PORT
STREAM_PORT = n3env.DEFAULT_STREAM_PORT
# 网络层探活备用端口：4444 没监听时，设备上总有 dji 服务在听这些端口，
# 任一端口 open/refused 都能证明 RNDIS 的 TCP 通路是好的（ping 只能证明 ICMP）。
FALLBACK_PORTS = (21, 22, 23, 53)
DEFAULT_BITRATE = 40
TOTAL_STEPS = 9

RUN_RCE = os.path.join(HERE, "run_rce.py")
RCE_LOG_DIR = os.path.join(REPO_ROOT, "logs", "rce")

TMP_DIR = "/data/local/tmp"
STAGE_DIR = "/blackbox"
VENDOR_DIR = "/vendor"
MODS_LIST_PATH = TMP_DIR + "/n3mods.list"
MODS_LOG = TMP_DIR + "/n3mods.log"
GLASSES_LOG = "/blackbox/glasses.log"

# 两个设备端路线（都靠同一个 /vendor/n3mods.so loader）：
#   A encstream：LCDC 写回 → 第二个 vc8000e → 5573（高码率；要求录制关、与 Graph1 抢编码器）
#   B videoout ：读已编码的 zv900_app_liveview_chn → 5571（10 Mbps；只读消费者，可与录制共存）
MODE_ENC = "encstream"
MODE_VIDEOOUT = "videoout"
MODE = MODE_ENC
# A 模式的布防顺序：默认先起 liveview 再 arm；arm_first 是先 arm 占 reader 再起管线
# （用于验证「写回通道被 vendor 管线抢先消费」这个假设，见 logs/experiments/）
ARM_ORDER = "liveview_first"

ENC_BITRATE = TMP_DIR + "/encstream_bitrate"
ENC_LOCK = TMP_DIR + "/encstream_lock"
ENC_STAT = TMP_DIR + "/encstream.stat"
ENC_ON = TMP_DIR + "/encstream_on"
ENC_CHAN = TMP_DIR + "/encstream_chan"

VOUT_ON = TMP_DIR + "/videoout_on"
VOUT_STAT = TMP_DIR + "/videoout.stat"

# 运行期按 --mode 填充（见 set_mode）
MOD_SOURCES: list[tuple[str, str]] = []
MODS_LIST_CONTENT = ""
ARM_PATH = ENC_ON
STAT_PATH = ENC_STAT


def _resolve(name: str) -> tuple[str, str]:
    """载荷解析：n3env 在 third_party/（优先）→ sources/（旧布局）里找。"""
    return name, (n3env.find_mod(name) or (n3env.mod_candidates(name) or [""])[0])


def set_mode(mode: str, port: int | None = None) -> None:
    """按模式设置全局路径/端口/载荷清单。必须在 main() 里、用任何步骤之前调用。"""
    global MODE, STREAM_PORT, MOD_SOURCES, MODS_LIST_CONTENT, ARM_PATH, STAT_PATH
    MODE = MODE_VIDEOOUT if mode == MODE_VIDEOOUT else MODE_ENC
    if MODE == MODE_VIDEOOUT:
        STREAM_PORT = port or 5571
        MOD_SOURCES = [_resolve("n3mods.so"), _resolve("n3videoout.so")]
        MODS_LIST_CONTENT = "/vendor/n3videoout.so"
        ARM_PATH, STAT_PATH = VOUT_ON, VOUT_STAT
    else:
        STREAM_PORT = port or 5573
        MOD_SOURCES = [_resolve("n3mods.so"), _resolve("n3encstream.so")]
        MODS_LIST_CONTENT = "/vendor/n3encstream.so"
        ARM_PATH, STAT_PATH = ENC_ON, ENC_STAT

UI_BIN = "/system/bin/dji_glasses"
# 12 §7.4 的启动方式，但**改走 4444 root shell 单次执行**：实测 dji_blackbox
# 的 RCE handler 会把注入的 payload 执行两次，导致一次启动拉起两个
# dji_glasses 实例（两个 mod worker 抢 encstream_lock，输的那个打
# "duplicate instance, exit" 后永久退出）。用 4444 shell 启动只执行一次。
UI_LAUNCH = (
    "(LD_PRELOAD=/vendor/n3mods.so setsid %s -g -f "
    ">%s 2>&1 < /dev/null &); sleep 1; echo N3_UI_LAUNCHED" % (UI_BIN, GLASSES_LOG)
)
# 12 §4.2：rndis0 netdev 半死时复位（UI 重启 / liveview 自测后经常要重来）
RNDIS_FIX = (
    "foo;ifconfig rndis0 down; sleep 1; ifconfig rndis0 up; "
    "sleep 1; ifconfig rndis0 %s netmask 255.255.255.0 up; true" % HOST
)
assert len(RNDIS_FIX) <= 254, "RNDIS_FIX 超过 RCE 255 B 上限"

# ---------------------------------------------------------------------------
# 输出（全部中文，统一前缀）
# ---------------------------------------------------------------------------


def _p(msg: str = "") -> None:
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def step(n: int, msg: str) -> None:
    _p("[step %d/%d] %s" % (n, TOTAL_STEPS, msg))


def ok(msg: str) -> None:
    _p("[ok] " + msg)


def warn(msg: str) -> None:
    _p("[warn] " + msg)


def info(msg: str) -> None:
    _p("[info] " + msg)


def err(msg: str) -> None:
    _p("[error] " + msg)


def plan(msg: str) -> None:
    _p("[plan] " + msg)


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class N3Error(Exception):
    """带退出码的可执行错误：message 里必须给出下一步。"""

    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def local_md5(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def human_kb(n: int) -> str:
    return "%.1f KB" % (n / 1024.0) if n < 1024 * 1024 else "%.2f MB" % (n / 1048576.0)


def _tail(text: str, lines: int = 6) -> str:
    rows = [ln for ln in (text or "").splitlines() if ln.strip()]
    return "\n".join(rows[-lines:])


def _rce_hint(out: str) -> str:
    """把 run_rce.py 的失败输出翻译成可执行的下一步。"""
    low = (out or "").lower()
    hint = "RCE 调用失败。"
    if "claim" in low and "-5" in (out or ""):
        hint += (" MI_04 被占用（多半是 DJI Assistant 2）：先 "
                 "Stop-Process -Name DJIBrowser,DJIService 再重跑。")
    elif "no n3 on usb" in low:
        hint += " 设备没枚举：换线/换口，眼镜菜单开「OTG 有线连接」。"
    elif "traceback" in low:
        hint += " 见输出尾部异常。"
    elif "timeout" in low:
        hint += " run_rce.py 自身超时，检查设备是否还在。"
    else:
        hint += " 先 python doctor.py 确认 13 OK。"
    tail = _tail(out, 8)
    return hint + ("\n  输出尾部：\n" + tail if tail else "")


# ---------------------------------------------------------------------------
# Device：本脚本唯一的设备句柄（4444 shell + RCE + socket 探测）
# ---------------------------------------------------------------------------


class Device:
    """封装对眼镜的所有访问；gsh 协议复用 tools/gsh.py，不复制。"""

    def __init__(self, host: str = HOST):
        self.host = host

    # ---- 网络探测 ----

    def port_status(self, port: int, timeout: float = 2.0) -> str:
        """返回 open / refused / timeout / error:xxx。

        区分法：refused = 能收到 TCP RST（网络通、端口没监听）；
        timeout = 完全没回包（rndis0 半死 / 没插好）。
        """
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect((self.host, port))
            return "open"
        except ConnectionRefusedError:
            return "refused"
        except socket.timeout:
            return "timeout"
        except OSError as exc:  # noqa: BLE001 - 统一归一到字符串状态
            code = getattr(exc, "winerror", None)
            if code in (10061,):
                return "refused"
            if code in (10060, 10065):
                return "timeout"
            text = str(exc)
            if "refused" in text.lower():
                return "refused"
            if "timed out" in text.lower():
                return "timeout"
            return "error:%s" % exc
        finally:
            try:
                s.close()
            except OSError:
                pass

    def port_open(self, port: int, timeout: float = 2.0) -> bool:
        return self.port_status(port, timeout) == "open"

    def stream_listening(self, timeout: float = 15.0) -> bool:
        """用设备侧 netstat 判断 5573 是否 LISTEN —— 不建立 TCP 连接。

        mod 一次只服务一个 client，且不会主动踢掉半死连接；用 socket connect
        探测会留下 ESTABLISHED 僵尸客户端，把真正的取流方（n3_vcam.py /
        gstream_pull.py）堵住。所以 5573 一律用 netstat 判断。
        """
        return self.sh_ok(
            "netstat -lnt 2>/dev/null | grep ':%d ' | grep -q LISTEN"
            % STREAM_PORT, timeout=timeout)

    def wait_open(self, port: int, timeout: float = 20.0,
                  interval: float = 0.5) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            if self.port_open(port, timeout=min(2.0, max(0.5, timeout))):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)

    def probe_network(self) -> tuple[bool, int | None, str]:
        """判断 RNDIS TCP 通路是否通。

        先探 4444；再退到设备侧的 dji 服务端口（21/22/23/53）。只要拿到
        TCP 握手成功或 RST（refused）就说明网络层是通的 —— 本机实测：网络
        刚恢复、4444 还没监听时，发往 4444 的 SYN 可能被静默丢弃（timeout），
        所以不能只用 4444 判断网络死活。
        """
        st = self.port_status(SHELL_PORT)
        if st in ("open", "refused"):
            return True, SHELL_PORT, st
        for port in FALLBACK_PORTS:
            pst = self.port_status(port, timeout=1.5)
            if pst in ("open", "refused"):
                return True, port, pst
        return False, None, st

    def wait_network(self, timeout: float = 8.0) -> tuple[bool, int | None, str]:
        """等 RNDIS 就绪；返回 (是否通, 证据端口, 4444 状态)。"""
        deadline = time.monotonic() + timeout
        net_ok, port, st = self.probe_network()
        while not net_ok and time.monotonic() < deadline:
            time.sleep(1.0)
            net_ok, port, st = self.probe_network()
        return net_ok, port, st

    # ---- 4444 root shell ----

    def sh(self, cmd: str, timeout: float = 30.0) -> dict:
        import gsh  # 复用现有 4444 协议实现，不复制三份
        try:
            return gsh.run(cmd, timeout=timeout)
        except gsh.ShellUnavailable as exc:
            raise N3Error(
                3,
                "4444 root shell 不可用：%s\n"
                "  下一步：python run_rce.py --shell --send --yes，再重跑本脚本"
                % exc,
            ) from exc

    def sh_out(self, cmd: str, timeout: float = 30.0) -> str:
        return self.sh(cmd, timeout).get("stdout", "")

    def sh_ok(self, cmd: str, timeout: float = 30.0) -> bool:
        return self.sh(cmd, timeout).get("rc") == 0

    # ---- 文件 ----

    def exists(self, path: str) -> bool:
        out = self.sh_out("test -e %s && echo Y || echo N" % path, timeout=20)
        rows = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return bool(rows) and rows[-1] == "Y"

    def md5(self, path: str):
        """远端文件 md5；不存在/不可读返回 None。"""
        out = self.sh_out("md5sum %s 2>/dev/null" % path, timeout=30)
        m = re.search(r"\b([0-9a-fA-F]{32})\b", out)
        return m.group(1).lower() if m else None

    def cat(self, path: str) -> str:
        return self.sh_out("cat %s 2>/dev/null" % path, timeout=20)

    def install_atomic(self, src: str, dst: str) -> None:
        """cp 到 .n3new 再 rename：不 truncate 正在被 mmap 的旧 .so。"""
        tmp = dst + ".n3new"
        self.sh(
            "rm -f %s; cp %s %s && chmod 644 %s && mv -f %s %s"
            % (tmp, src, tmp, tmp, tmp, dst),
            timeout=60,
        )
        if not self.exists(dst):
            raise N3Error(3, "部署 %s 失败（文件不存在）\n"
                             "  下一步：确认 /vendor 已 remount rw、/blackbox 里有副本" % dst)

    def remount_vendor_rw(self) -> str:
        out = self.sh_out(
            "mount -o remount,rw /vendor 2>&1; mount | grep ' /vendor '", timeout=30
        )
        if " rw" not in out and "(rw" not in out:
            raise N3Error(
                3,
                "remount /vendor rw 失败：%s\n"
                "  下一步：确认设备 root（run_rce.py --probe 应 e8）后重试" % out.strip(),
            )
        return out.strip()

    # ---- RCE（subprocess 调 run_rce.py，不复制协议） ----

    def _rce_base(self, extra: list[str], timeout: float) -> dict:
        argv = [sys.executable, RUN_RCE] + extra
        # PYTHONUTF8=1：exp_blackbox_rce 用默认编码写日志，传输异常信息里可能含
        # 非 GBK 字符（如 '\ufffd'），Windows 下会 UnicodeEncodeError 把 RCE 搞崩。
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        try:
            proc = subprocess.run(
                argv,
                cwd=HERE,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "tag": "timeout", "out": "run_rce.py 超时（%ss）" % timeout}
        out = (proc.stdout or "") + (proc.stderr or "")
        tag = "?"
        m = re.search(r"->\s*([0-9a-fA-F]{2})\s*\(", out)
        if m:
            tag = m.group(1).lower()
        elif "silent" in out:
            tag = "silent"
        okflag = proc.returncode == 0
        for bad in ("!!", "no N3 on USB", "cannot open MI", "Traceback"):
            if bad in out:
                okflag = False
        return {"ok": okflag, "tag": tag, "out": out, "rc": proc.returncode}

    def rce_shell(self, timeout: float = 60.0) -> dict:
        return self._rce_base(
            ["--shell", "--send", "--yes", "--log-dir", RCE_LOG_DIR], timeout
        )

    def rce_cmd(self, cmd: str, wait: float | None = None,
                timeout: float = 60.0) -> dict:
        extra = ["--cmd", cmd, "--send", "--yes", "--log-dir", RCE_LOG_DIR]
        if wait is not None:
            extra += ["--wait", str(wait)]
        res = self._rce_base(extra, timeout)
        if not res["ok"]:
            raise N3Error(3, _rce_hint(res["out"]))
        return res

    # ---- 上传（base64 分块 + md5 校验） ----

    def upload(self, local_path: str, remote_path: str, label: str = "") -> str:
        """把本地文件传到远端；返回远端 md5（调用方负责与本地比对）。"""
        label = label or os.path.basename(local_path)
        with open(local_path, "rb") as f:
            raw = f.read()
        b64 = base64.b64encode(raw).decode("ascii")
        b64_remote = remote_path + ".b64"
        self.sh("rm -f %s" % b64_remote, timeout=20)

        chunk_size = 8000          # 12 §7.2：每块 ≤ 8000 字符
        batch = 4                  # 每批 4 块 = 一次 gsh 往返
        chunks = [b64[i:i + chunk_size] for i in range(0, len(b64), chunk_size)]
        total_batches = (len(chunks) + batch - 1) // batch
        t0 = time.monotonic()
        next_report = 25
        for bi in range(0, len(chunks), batch):
            lines = [
                "printf '%s' '" + c + "' >> " + b64_remote
                for c in chunks[bi:bi + batch]
            ]
            res = self.sh("\n".join(lines), timeout=90)
            if res.get("truncated"):
                raise N3Error(
                    3,
                    "上传 %s 超时/截断（第 %d/%d 批）\n"
                    "  下一步：重跑本脚本（会重新上传，已完成的部署不会重复）"
                    % (label, bi // batch + 1, total_batches),
                )
            done = min(bi + batch, len(chunks))
            pct = done * 100 // len(chunks)
            if pct >= next_report or done == len(chunks):
                info("上传 %s：%d%%（%d/%d 块，%s base64）"
                     % (label, pct, done, len(chunks), human_kb(len(b64))))
                while pct >= next_report:
                    next_report += 25

        res = self.sh(
            "base64 -d %s > %s; rc=$?; rm -f %s; echo RC=$rc; md5sum %s 2>/dev/null"
            % (b64_remote, remote_path, b64_remote, remote_path),
            timeout=120,
        )
        out = res.get("stdout", "")
        m = re.search(r"RC=(\d+)", out)
        rc = int(m.group(1)) if m else -1
        if rc != 0:
            raise N3Error(
                3,
                "设备侧 base64 -d %s 失败（rc=%d）\n"
                "  下一步：重跑本脚本；若反复失败检查 /blackbox 是否可写（4.1 G rw）"
                % (label, rc),
            )
        got = re.search(r"\b([0-9a-fA-F]{32})\b", out)
        got_md5 = got.group(1).lower() if got else None
        info("上传 %s 完成：%s / %.1f s / md5 %s"
             % (label, human_kb(len(raw)), time.monotonic() - t0,
                (got_md5 or "?")[:8] + "…"))
        return got_md5 or ""

    # ---- UI / mod 状态 ----

    def get_pids(self) -> list[int]:
        out = self.sh_out("pidof dji_glasses", timeout=15)
        return [int(x) for x in out.split() if x.isdigit()]

    def init_svc(self) -> str:
        return self.sh_out("getprop init.svc.dji_glasses", timeout=15).strip()

    def ui_has_mod(self, name: str = "n3mods.so") -> bool:
        """UI 进程的 /proc/<pid>/maps 里是否有某个 .so（默认 loader）。

        传具体 mod 名（n3encstream.so / n3videoout.so）可以区分"当前 UI 带的是哪条路线"：
        loader 是 dlopen 的，被 dlopen 的 .so 同样会出现在 maps 里。
        """
        for pid in self.get_pids():
            out = self.sh_out(
                "grep -c %s /proc/%d/maps 2>/dev/null" % (name, pid),
                timeout=15,
            )
            for row in out.splitlines():
                row = row.strip()
                if row.isdigit() and int(row) > 0:
                    return True
        return False

    def mod_log_loaded(self) -> bool:
        out = self.sh_out("tail -8 %s 2>/dev/null" % MODS_LOG, timeout=15)
        return ("loaded %s" % MODS_LIST_CONTENT) in out


# ---------------------------------------------------------------------------
# 步骤 1：枚举
# ---------------------------------------------------------------------------


def enumerate_n3(wait_s: float):
    """返回 2ca3:0020 节点列表；wait_s 秒内没等到返回 None。"""
    try:
        import dji_usb
    except Exception as exc:  # noqa: BLE001 - 32 位 Python / DLL 缺失等
        err("无法加载 dji_usb.py：%s" % exc)
        return None
    deadline = time.monotonic() + wait_s
    announced = False
    while True:
        try:
            nodes = dji_usb.list_devices()
        except Exception as exc:  # noqa: BLE001 - 探活不抛
            nodes = []
            if not announced:
                warn("libusb0 枚举异常：%s" % exc)
                announced = True
        found = [n for n in nodes
                 if n[0] == dji_usb.VID_DJI and n[1] == dji_usb.PID_GOGGLES_N3]
        if found:
            return found
        if time.monotonic() >= deadline:
            return None
        time.sleep(1.0)


_ENUM_HINT = (
    "请确认：1) 数据线插稳、换一根非充电线；2) 眼镜里开「设置 → 关于 → "
    "OTG 有线连接」（PC 模式 USB 应为 2ca3:0020）；3) 关掉 DJI Assistant 2 "
    "（它会独占 MI_04）；4) 跑 python doctor.py 看细节。"
)


# ---------------------------------------------------------------------------
# 步骤 2/3：RNDIS 网络 + root shell
# ---------------------------------------------------------------------------


def _rndis_reset(dev: Device) -> None:
    info("RCE 执行 12 §4.2 的 rndis0 复位（down/up + 重设 192.168.60.2）")
    res = dev.rce_cmd(RNDIS_FIX, wait=4.0, timeout=90)
    tag = res["tag"]
    if tag == "00":
        ok("rndis0 复位命令已执行（system() 返回 0）")
    elif tag == "silent":
        warn("RCE 没回包（命令可能仍在执行），继续观察网络")
    else:
        raise N3Error(
            3,
            "rndis0 复位失败（RCE 返回 %s）\n"
            "  下一步：拔插 USB 后重跑；仍不行重启眼镜（长按电源 8 s）" % tag,
        )


def ensure_network_and_shell(dev: Device) -> None:
    # ---- 步骤 2 ----
    step(2, "RNDIS 网络（socket 探测 %s:%d，比 ping 可靠）" % (HOST, SHELL_PORT))
    net_ok, port, st = dev.wait_network(8.0)
    if st == "open":
        ok("%s 可达，4444 shell 已在监听" % HOST)
    elif net_ok:
        ok("%s 网络层可达（证据端口 %d:%s），4444 尚未监听" % (HOST, port, st))
    else:
        if st == "timeout":
            warn("%s 无响应 → 疑似 rndis0 netdev 半死（12 §4.1）" % HOST)
        else:
            warn("网络探测异常（%s），按网络不通处理" % st)
        _rndis_reset(dev)
        info("等待 RNDIS 恢复（最多 40 s；刚开机/刚复位时网卡要十几秒才通）")
        t_net = time.monotonic()
        net_ok, port, st = dev.wait_network(40.0)
        if not net_ok:
            warn("40 s 仍不通 → 再复位一次 rndis0，再等 20 s")
            _rndis_reset(dev)
            net_ok, port, st = dev.wait_network(20.0)
        if not net_ok:
            raise N3Error(
                3,
                "rndis0 复位后 %s 仍不可达（4444=%s）\n"
                "  下一步：拔插 USB 让 Windows 重新枚举网卡（设备管理器里看"
                "「Remote NDIS」是否 Up）；仍不行重启眼镜" % (HOST, st),
            )
        ok("RNDIS 已恢复（等待 %.0f s，证据端口 %d:%s）"
           % (time.monotonic() - t_net, port, st))

    # ---- 步骤 3 ----
    step(3, "root shell（%s:%d）" % (HOST, SHELL_PORT))
    for attempt in (1, 2):
        st = dev.port_status(SHELL_PORT)
        if st == "open":
            if attempt == 1:
                ok("4444 root shell 已在（复用现有 nc 监听）")
            else:
                ok("4444 root shell 已就绪（第 %d 次尝试）" % attempt)
            return
        info("4444 未监听（%s）→ 调用 run_rce.py --shell --send --yes%s（12 §7.0）"
             % (st, "" if attempt == 1 else "，第 2 次"))
        res = dev.rce_shell()
        if res["tag"] == "00":
            ok("dji_blackbox RCE 已下发 root shell（system() 返回 0）")
        elif res["tag"] == "silent":
            warn("RCE 无回包，以 4444 是否连通为准")
        else:
            warn("RCE 回复 %s（预期 00），以 4444 是否连通为准" % res["tag"])
        if dev.wait_open(SHELL_PORT, timeout=20.0):
            ok("4444 root shell 已就绪（uid=0 / u:r:dji_services:s0）")
            return
        time.sleep(2.0)
    raise N3Error(
        3,
        "RCE 已下发两次但 4444 仍未监听。\n"
        "  下一步：1) python run_rce.py --probe --send --yes 应回 e8；"
        "2) 确认 RNDIS 通（ping 192.168.60.2）；3) 重跑本脚本",
    )


# ---------------------------------------------------------------------------
# 步骤 4：设备侧目录
# ---------------------------------------------------------------------------


def ensure_tmp_dir(dev: Device) -> None:
    step(4, "设备侧目录 %s（fw0900 默认不存在，见 12 §6.4）" % TMP_DIR)
    if dev.exists(TMP_DIR):
        ok("%s 已存在" % TMP_DIR)
        return
    dev.sh("mkdir -p %s" % TMP_DIR, timeout=20)
    if not dev.exists(TMP_DIR):
        raise N3Error(3, "mkdir -p %s 失败\n  下一步：确认 root shell 是 uid=0" % TMP_DIR)
    ok("已创建 %s" % TMP_DIR)


# ---------------------------------------------------------------------------
# 步骤 5/6：传 mod + 部署到 /vendor
# ---------------------------------------------------------------------------


def ensure_mods(dev: Device, force: bool) -> bool:
    """返回 True 表示 /vendor 里有文件被更新（需要重启 UI 才生效）。"""
    for name, src in MOD_SOURCES:
        if not os.path.isfile(src):
            raise N3Error(
                1,
                "找不到 mod 源文件：%s\n%s" % (name, n3env.mod_hint(name)),
            )

    # ---- 步骤 5 ----
    step(5, "传 mod 到设备（base64 分块 → %s，md5 校验）" % STAGE_DIR)
    to_install: list[tuple[str, str, str, str]] = []
    for name, src in MOD_SOURCES:
        lmd5 = local_md5(src)
        vpath = VENDOR_DIR + "/" + name
        bpath = STAGE_DIR + "/" + name
        if not force:
            vmd5 = dev.md5(vpath)
            if vmd5 == lmd5:
                ok("%s：/vendor 已一致（md5 %s…），跳过传输与部署" % (name, lmd5[:8]))
                continue
            if vmd5:
                warn("%s：/vendor 版本不一致（%s… ≠ %s…），将重新部署"
                     % (name, vmd5[:8], lmd5[:8]))
        bmd5 = None if force else dev.md5(bpath)
        if bmd5 == lmd5:
            ok("%s：%s 已有一致副本（md5 %s…），跳过上传"
               % (name, bpath, lmd5[:8]))
        else:
            info("%s：开始上传（%s）" % (name, human_kb(os.path.getsize(src))))
            got = dev.upload(src, bpath, label=name)
            if got != lmd5:
                raise N3Error(
                    3,
                    "%s 上传后 md5 不一致（设备 %s… ≠ 本地 %s…）\n"
                    "  下一步：重跑本脚本；反复失败检查 /blackbox 空间与 RNDIS 稳定性"
                    % (name, (got or "?")[:8], lmd5[:8]),
                )
            ok("%s：md5 校验通过（%s…）" % (name, lmd5[:8]))
        to_install.append((name, bpath, vpath, lmd5))

    # ---- 步骤 6 ----
    step(6, "部署到 %s（唯一允许 LD_PRELOAD 的位置，见 12 §6.4）" % VENDOR_DIR)
    changed = False
    if to_install:
        dev.remount_vendor_rw()
        ok("%s 已 remount rw" % VENDOR_DIR)
        for name, bpath, vpath, lmd5 in to_install:
            dev.install_atomic(bpath, vpath)
            got = dev.md5(vpath)
            if got != lmd5:
                raise N3Error(
                    3,
                    "%s md5 校验失败（%s… ≠ %s…）\n  下一步：重跑本脚本 --force"
                    % (vpath, (got or "?")[:8], lmd5[:8]),
                )
            ok("%s 就位（644，md5 %s…）" % (vpath, lmd5[:8]))
            changed = True
    else:
        ok("两个 .so 在 /vendor 均已是最新，跳过 remount/cp")

    cur = dev.cat(MODS_LIST_PATH).strip()
    if force or cur != MODS_LIST_CONTENT:
        dev.sh("printf '%s' '" + MODS_LIST_CONTENT + "' > " + MODS_LIST_PATH,
               timeout=20)
        ok("已写 %s = %s" % (MODS_LIST_PATH, MODS_LIST_CONTENT))
    else:
        ok("%s 已正确（%s）" % (MODS_LIST_PATH, MODS_LIST_CONTENT))
    return changed


def verify_mods_deployed(dev: Device) -> None:
    """--arm-only：只校验 /vendor 里的 mod 是最新的，不做任何传输/部署。"""
    missing = []
    for name, src in MOD_SOURCES:
        if not os.path.isfile(src):
            raise N3Error(1, "找不到本地 mod 源文件：%s\n%s"
                          % (name, n3env.mod_hint(name)))
        lmd5 = local_md5(src)
        vmd5 = dev.md5(VENDOR_DIR + "/" + name)
        if vmd5 != lmd5:
            missing.append("%s（设备 %s… / 本地 %s…）"
                           % (name, (vmd5 or "缺失")[:8], lmd5[:8]))
    if missing:
        raise N3Error(
            5,
            "--arm-only 不传文件，但 /vendor 里的 mod 不是最新：%s\n"
            "  下一步：先跑一次 python n3_start.py（完整部署），再用 --arm-only"
            % "；".join(missing),
        )
    ok("/vendor 里两个 mod 都已是最新（--arm-only 不传文件）")


# ---------------------------------------------------------------------------
# 步骤 7：重启 UI 加载 mod
# ---------------------------------------------------------------------------


def stop_ui_all(dev: Device) -> None:
    """ctl.stop + 循环 kill -9，直到 pidof dji_glasses 为空。

    实测：手工 setsid 启动的 UI 进程其实是 dji_services 域（没有 init 的域
    迁移），4444 root shell 可以直接 kill -9（12 §6.4 说的"杀不掉"只在
    不尝试 kill 的情况下成立）。
    """
    info("setprop ctl.stop dji_glasses（停 init 托管的那份 UI）")
    dev.sh("setprop ctl.stop dji_glasses", timeout=20)
    time.sleep(2)
    pids = dev.get_pids()
    if pids:
        warn("ctl.stop 后仍有 dji_glasses（pid %s）→ 手工启动的 UI，"
             "逐个 kill -9 清干净" % " ".join(map(str, pids)))
    for _ in range(10):
        pids = dev.get_pids()
        if not pids:
            break
        dev.sh("kill -9 " + " ".join(map(str, pids)) + " 2>/dev/null; true",
               timeout=15)
        time.sleep(0.5)
    pids = dev.get_pids()
    if pids:
        raise N3Error(
            4,
            "dji_glasses 仍杀不掉（pid %s）。\n"
            "  下一步：请重启一次眼镜（长按电源 8 s，或 "
            "python run_rce.py --cmd \"foo;reboot\" --send --yes），"
            "再跑 python n3_start.py" % " ".join(map(str, pids)),
        )
    ok("dji_glasses 已全部停止（pidof 为空）")


# ---------------------------------------------------------------------------
# 步骤 3 后：启动模式检查（充电启动模式会跳过整套 UI/媒体栈）
# ---------------------------------------------------------------------------

BOOTMODE_PATH = "/sys/devices/platform/soc/soc:bootmode/bootmode"


def read_bootmode(dev: Device) -> str | None:
    """0 = normal，1 = charger bootmode；读不到返回 None。"""
    out = dev.sh_out("cat %s 2>/dev/null" % BOOTMODE_PATH, timeout=15).strip()
    return out or None


def ensure_normal_bootmode(dev: Device) -> None:
    """充电启动模式下固件不启动 UI/媒体栈，继续布防只会白折腾。

    证据：/system/bin/product_config.sh 第 147 行 `if [ $bootmode == '1' ]`
    → "charger bootmode, do not start service"；本机实测见
    logs/diag/charger_bootmode_2026-12-11.txt。
    """
    bm = read_bootmode(dev)
    if bm is None:
        warn("读不到 bootmode（%s），跳过启动模式检查" % BOOTMODE_PATH)
        return
    if bm != "1":
        ok("启动模式正常（bootmode=%s）" % bm)
        return
    raise N3Error(
        8,
        "眼镜处于**充电启动模式**（bootmode=1）：固件按设计不会启动 UI/媒体栈，"
        "dji_glasses 起来就退出（status 0），布防必然失败。\n"
        "  下一步：**拔掉 USB → 长按电源键开机 → 等 UI 亮起后再插线**，然后重跑本脚本。\n"
        "  若拔线开机仍是 1：先充电 20–30 分钟；仍不行用 DJI Assistant 2 修复固件。\n"
        "  不要 setprop 硬拉服务（media_server 会 SIGABRT: rmlsync channel）。\n"
        "  实测记录：logs/diag/charger_bootmode_2026-12-11.txt",
    )


# ---------------------------------------------------------------------------
# 步骤 7 前置：录制/编码器占用预检（Graph1）
# ---------------------------------------------------------------------------

RECORDER_TAG = "OMXVC8000Enc"


def recorder_input_count(dev: Device) -> int | None:
    """读 Graph1（厂商常驻录制图）的 encoder input count；读不到返回 None。

    判据来自上游 E420Z（app/gstream.py::_vendor_encoder_busy）：该 tag 每秒打一行
    ``Graph1 ... input count N``；单行可能是陈旧日志，所以必须隔 1 s 以上比两次。
    """
    out = dev.sh_out(
        "logcat -d -s %s 2>/dev/null | grep 'Graph1.*input count' | tail -1"
        % RECORDER_TAG,
        timeout=25,
    )
    m = re.search(r"input count\s+(\d+)", out or "")
    return int(m.group(1)) if m else None


def vendor_encoder_busy(dev: Device, gap: float = 1.2) -> bool:
    """True = Graph1 正在产帧（录制/即录即回放占着 vc8000e）。

    与上游一致：**读不到 ``Graph1.*input count`` 就按“未占用”处理**。
    2026-12-10 实测（logs/measurements/graph1_2026-12-10.txt）：
    录制开 → 该行存在；录制关 → 该行完全不出现（tag 只剩 logcat 分隔行）。
    """
    a = recorder_input_count(dev)
    if a is None:
        return False
    time.sleep(gap)
    b = recorder_input_count(dev)
    if b is None:
        return False
    return b > a


def preflight_recorder(dev: Device, skip: bool = False) -> None:
    """开第二个 vc8000e 之前的护栏：Graph1 已经占着同一颗编码核时直接拒绝。

    证据：third_party/e420z/ref/GSTREAM.md §Internal recorder / encoder conflict
    （第二个 OMX 实例会让 UI 崩在 VC8000EVideoEnc::processBuffer+2844）。
    本检查在停 UI **之前**执行，被拒绝时设备状态完全没变。
    """
    if skip:
        warn("--skip-recorder-check：跳过 Graph1 预检"
             "（眼镜正在录制时可能把 UI 带崩）")
        return

    if vendor_encoder_busy(dev):
        raise N3Error(
            7,
            "眼镜自带的录制/即录即回放正占用 vc8000e（Graph1 在持续产帧）。\n"
            "  原因：我们的 mod 要开**第二个** vc8000e 实例，与 Graph1 抢同一颗编码核，"
            "会把 UI 崩在 VC8000EVideoEnc::processBuffer。\n"
            "  下一步：在眼镜菜单里关掉「录制 / 即录即回放」，常见路径是"
            " 设置 → 相机 → 高级相机设置 → 相机视野录制 = OFF（不同固件菜单名可能不同），"
            "关掉后重跑本脚本；\n"
            "          若确认是误判（logcat 里 Graph1 输出来自别的进程），加 "
            "--skip-recorder-check 跳过。\n"
            "  实测记录：logs/measurements/graph1_2026-12-10.txt",
        )
    ok("Graph1 未产帧（录制/即录即放已关，或本来就没有产帧日志）"
       "→ 可以安全开第二个编码器")


def restart_ui(dev: Device, check_recorder: bool = True) -> None:
    pids = dev.get_pids()
    svc = dev.init_svc()
    info("当前 dji_glasses pid=%s，init.svc.dji_glasses=%s"
         % (" ".join(map(str, pids)) or "无", svc or "?"))

    # 先预检再动手：Graph1 占着 vc8000e 时，第二个 OMX 实例会把 UI 带崩。
    # 放在 stop_ui_all 之前，这样被拒绝时设备状态完全没变。
    # videoout 模式只读已编码流、不开编码器，不需要这项预检。
    if MODE == MODE_VIDEOOUT:
        info("videoout 模式：不打开编码器 → 跳过 Graph1 录制预检（可与录制共存）")
        preflight_recorder(dev, skip=True)
    else:
        preflight_recorder(dev, skip=not check_recorder)

    stop_ui_all(dev)

    # 关键（E420Z v1.7.0 起）：marker/lock 残留会让新 UI 里的 mod 在启动时
    # 立刻看到 marker 就去 arm；若 lock 还在（上次 UI 崩溃留下的），mod 的
    # worker 线程会打 "duplicate instance, exit" 并永久退出 —— 之后 touch
    # marker 再也不会 arm。所以启动 UI 前必须把状态文件清干净。
    info("清理 mod 状态文件（marker/lock/stat/chan），避免新 UI 撞 stale lock")
    dev.sh("rm -f %s %s %s %s %s %s"
           % (ENC_ON, ENC_LOCK, ENC_STAT, ENC_CHAN, VOUT_ON, VOUT_STAT),
           timeout=20)

    # 走 4444 shell 单次执行（RCE handler 会把 payload 跑两遍 → 两个 UI 实例）
    info("经 4444 shell 用 LD_PRELOAD=%s/n3mods.so 拉起 UI（12 §7.4）"
         % VENDOR_DIR)
    res = dev.sh(UI_LAUNCH, timeout=30)
    if "N3_UI_LAUNCHED" not in (res.get("stdout") or ""):
        warn("UI 启动命令没有回显 N3_UI_LAUNCHED（rc=%s），继续看进程"
             % res.get("rc"))

    info("等待 UI 进程出现（最多 10 s）")
    pids = []
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        pids = dev.get_pids()
        if pids:
            break
        time.sleep(0.5)
    if not pids:
        glass = dev.sh_out("tail -15 %s 2>/dev/null" % GLASSES_LOG, timeout=20)
        raise N3Error(
            5,
            "UI 没起来（pidof dji_glasses 为空）。\n"
            "  排查：1) ls -l /vendor/n3mods.so（必须存在且 644，否则 LD_PRELOAD "
            "会让 setsid 直接 CANNOT LINK）；2) tail %s。\n  glasses.log 尾部：\n%s"
            % (GLASSES_LOG, glass.strip() or "(空)"),
        )
    if len(pids) > 1:
        raise N3Error(
            5,
            "启动后出现 %d 个 dji_glasses 进程（%s），正常应为 1 个。\n"
            "  原因是启动命令被执行了两次：dji_blackbox 的 RCE handler 会把注入的 "
            "payload 跑两遍（所以本脚本改用 4444 shell 单次启动）。\n"
            "  下一步：kill -9 清干净后重跑本脚本；若反复出现重启眼镜"
            % (len(pids), " ".join(map(str, pids))),
        )
    ok("UI 已启动（pid %d，单实例）" % pids[0])

    info("等待 mod 加载（轮询 %s，最多 20 s）" % MODS_LOG)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if dev.mod_log_loaded():
            ok("n3mods.log 出现 loaded %s" % MODS_LIST_CONTENT)
            return
        time.sleep(1.0)
    tail = dev.sh_out("tail -10 %s 2>/dev/null" % MODS_LOG, timeout=20)
    glass = dev.sh_out("tail -8 %s 2>/dev/null" % GLASSES_LOG, timeout=20)
    raise N3Error(
        5,
        "20 s 内 mod 没加载（%s 里没有 loaded %s）。\n"
        "  排查：1) ls -l /vendor/*.so（应存在且 644）；2) /vendor 里文件是否"
        "被重启清掉；3) tail %s；4) /data/local/tmp 必须存在。\n"
        "  n3mods.log 尾部：\n%s\n  glasses.log 尾部：\n%s"
        % (MODS_LOG, GLASSES_LOG, tail.strip() or "(空)", glass.strip() or "(空)"),
    )


# ---------------------------------------------------------------------------
# 步骤 8：布防
# ---------------------------------------------------------------------------


def _wait_port(dev: Device, seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    last_note = 0.0
    while time.monotonic() < deadline:
        if dev.stream_listening():
            ok("%d 已监听" % STREAM_PORT)
            return True
        now = time.monotonic()
        if now - last_note >= 4.0:
            info("…仍在等 %d（已 %.0f s）" % (STREAM_PORT, now - (deadline - seconds)))
            last_note = now
        time.sleep(0.5)
    return False


def _arm_videoout(dev: Device, force: bool) -> None:
    """B 模式：只读已编码的 app-liveview 流（不碰编码器，可与录制共存）。"""
    step(8, "布防 videoout（marker → 等 %d 监听）" % STREAM_PORT)
    marker = dev.exists(VOUT_ON)
    listening = dev.stream_listening(timeout=15.0)
    if listening and marker and not force:
        ok("%d 已在监听 + marker 在 → 跳过布防（幂等）" % STREAM_PORT)
        return

    # 前置：app-liveview 必须在产流（否则读到的通道是空的）。mod 本身是只读消费者，
    # 这里是**脚本**负责把管线拉起来（厂商 zv900_app_liveview_test.sh 用的也是这套
    # func.on 0→1 边沿；enable 必须先置 1）。
    info("确保 app-liveview 在产流（func.on 0→1 边沿）")
    dev.sh("setprop test.applv.func.on 0; setprop test.applv.enable 1", timeout=20)
    time.sleep(0.6)
    dev.sh("setprop test.applv.func.on 1", timeout=20)
    time.sleep(4.0)
    out = dev.sh_out("logcat -d 2>/dev/null | grep -c 'stream statistic'", timeout=15).strip()
    try:
        n = int(out.splitlines()[-1]) if out else 0
    except ValueError:
        n = 0
    if n == 0:
        warn("logcat 里没有 'stream statistic'：app-liveview 可能没在产流"
             "（没有图传时通道是空的，B 也拿不到帧）")
    else:
        ok("app-liveview 在产流（%d 条统计日志）" % n)

    info("清 marker/stat（旧 stat 会误导判断）")
    dev.sh("rm -f %s %s" % (VOUT_ON, VOUT_STAT), timeout=20)
    info("创建 marker %s 触发 videoout arm" % VOUT_ON)
    dev.sh("touch %s" % VOUT_ON, timeout=20)
    ok("布防指令已下发，轮询 %s:%d（最多 20 s）" % (HOST, STREAM_PORT))
    if not _wait_port(dev):
        tail = dev.sh_out("tail -10 %s 2>/dev/null" % GLASSES_LOG, timeout=20)
        raise N3Error(
            6,
            "20 s 内 %d 未监听（videoout 布防失败）。\n"
            "  排查：1) app-liveview 是否在产流（logcat 里找 'stream statistic'，"
            "没有就先让眼镜显示实时画面）；2) /vendor/n3videoout.so 是否存在且 644；"
            "3) n3mods.log 里是否有 loaded /vendor/n3videoout.so；"
            "4) natartos.log 里看 [vout] 前缀。\n  glasses.log 尾部：\n%s"
            % (STREAM_PORT, tail.strip() or "(空)"),
        )


def arm(dev: Device, bitrate: int, force: bool) -> None:
    if MODE == MODE_VIDEOOUT:
        _arm_videoout(dev, force)
        return
    step(8, "布防（码率 + test.applv 通道 + marker → 等 %d 监听）" % STREAM_PORT)
    # mod 里 read_int_file(encstream_bitrate) 读的是 bps，且 < 5e6 会被钳到
    # 5 Mbps（mods/h264/encstream.c: omx_start）。所以这里写 Mbps*1e6。
    br_bps = bitrate * 1_000_000
    cur = dev.cat(ENC_BITRATE).strip()
    marker = dev.exists(ENC_ON)
    listening = dev.stream_listening(timeout=15.0)
    if listening and cur == str(br_bps) and marker and not force:
        ok("%d 已在监听 + 码率 %d Mbps 一致 → 跳过布防（幂等）"
           % (STREAM_PORT, bitrate))
        return

    if listening:
        info("5573 已在监听但参数有变 → 先删 marker 让 mod disarm，再按新参数 arm")
    info("写码率 %d Mbps = %d bps → %s" % (bitrate, br_bps, ENC_BITRATE))
    dev.sh("echo %d > %s" % (br_bps, ENC_BITRATE), timeout=20)
    # mod 的 arm 以 marker 出现为触发；同时清 lock（stale lock 会让 mod 的
    # worker 线程打 "duplicate instance, exit" 后永久退出）与 chan（避免旧的
    # 频道覆盖）。
    info("清 marker/lock/stat/chan（lock 残留会让 mod 报 duplicate instance 并退出）")
    dev.sh("rm -f %s %s %s %s" % (ENC_ON, ENC_LOCK, ENC_STAT, ENC_CHAN),
           timeout=20)
    # test.applv 的状态机是**属性边沿触发**的：只把 func.on 写成 1 不会启动，
    # 必须是 0 → 1。厂商脚本 zv900_app_liveview_test.sh 也是先 `func.on 0`、
    # `enable 1`，再 `func.on 1`。之前没做这个边沿，会出现「5573 在听但 frames=0」。
    def _start_applv() -> None:
        info("打开 test.applv 通道（func.on 0→1 边沿，enable=1）")
        dev.sh("setprop test.applv.func.on 0; setprop test.applv.enable 1", timeout=20)
        time.sleep(0.6)
        dev.sh("setprop test.applv.func.on 1", timeout=20)

    if ARM_ORDER == "arm_first":
        # 实验：先占住写回通道的 reader，再起 liveview（默认顺序可能让 vendor 管线先抢到）
        info("--arm-then-liveview：先 touch marker 占住 reader，再启动 liveview")
        dev.sh("touch %s" % ENC_ON, timeout=20)
        time.sleep(2.0)
        _start_applv()
        time.sleep(3.0)
    else:
        _start_applv()
        time.sleep(1.8)
        info("创建 marker %s 触发 mod arm" % ENC_ON)
        dev.sh("touch %s" % ENC_ON, timeout=20)
    ok("布防指令已下发，轮询 %s:%d（最多 20 s）" % (HOST, STREAM_PORT))

    deadline = time.monotonic() + 20
    last_note = 0.0
    while time.monotonic() < deadline:
        if dev.stream_listening():
            ok("%d 已监听" % STREAM_PORT)
            return
        now = time.monotonic()
        if now - last_note >= 4.0:
            info("…仍在等 %d（已 %.0f s）" % (STREAM_PORT, now - (deadline - 20)))
            last_note = now
        time.sleep(0.5)

    tail = dev.sh_out("tail -12 %s 2>/dev/null" % GLASSES_LOG, timeout=20)
    es_log = dev.sh_out("tail -8 %s 2>/dev/null" % MODS_LOG, timeout=20)
    pids = dev.get_pids()
    raise N3Error(
        6,
        "20 s 内 %d 未监听（布防失败）。\n"
        "  排查：1) 眼镜自身录制 / 即录即回放必须关闭（与第二个 vc8000e 冲突，"
        "会直接撞崩 UI）；2) getprop test.applv.enable 应为 1；3) pidof "
        "dji_glasses=%s；4) 若 natartos.log 里出现 \"duplicate instance, exit\"，"
        "说明 stale lock 已让 mod 的 worker 线程退出：先重启眼镜再重跑本脚本"
        "（手工 UI 下 --force 也只会提示你重启）。\n"
        "  glasses.log 尾部：\n%s\n  n3mods.log 尾部：\n%s"
        % (STREAM_PORT, " ".join(map(str, pids)) or "无",
           tail.strip() or "(空)", es_log.strip() or "(空)"),
    )


# ---------------------------------------------------------------------------
# 步骤 9：收尾
# ---------------------------------------------------------------------------


def summary(dev: Device, args, t0: float) -> None:
    step(9, "收尾")
    net = dev.sh_out("netstat -lnt 2>/dev/null | grep %d" % STREAM_PORT,
                     timeout=20).strip()
    ok("TCP %d 在监听：%s" % (STREAM_PORT, net.replace("\n", " | ")
                              if net else "(socket 探测成功，netstat 无输出)"))
    ok("总耗时 %.1f s（脚本启动 → %d 监听）" % (time.monotonic() - t0, STREAM_PORT))

    _p("")
    info("下一步（给 OBS 用）：")
    _p("       cd %s" % HERE)
    port_arg = "" if STREAM_PORT == n3env.DEFAULT_STREAM_PORT else " --port %d" % STREAM_PORT
    _p("       python n3_relay.py%s        # 常驻：设备 → udp://127.0.0.1:5000" % port_arg)
    _p("       OBS：媒体源 udp://127.0.0.1:5000?pkt_size=1316（mpegts，勾硬解）")
    _p("            录制 / 虚拟摄像头都在 OBS 里点（OBS 右下角「启动虚拟摄像头」）")
    # 这两个工具在精简仓库里被刻意去掉，只保留 relay → OBS 一条路
    if os.path.isfile(os.path.join(HERE, "gstream_pull.py")):
        _p("       备选：python gstream_pull.py --seconds 10%s --out logs/cap.h264"
           % port_arg)
    if os.path.isfile(os.path.join(HERE, "n3_vcam.py")):
        _p("       备选：python n3_vcam.py%s（不开 OBS 时的虚拟摄像头）" % port_arg)
    _p("       vlc tcp://%s:%d :demux=h264" % (HOST, STREAM_PORT))

    info("回滚（恢复官方状态）：")
    _p("       python gsh.py \"mount -o remount,rw /vendor; "
       "rm -f /vendor/n3mods.so /vendor/n3encstream.so /vendor/n3videoout.so; sync\"")
    _p("       然后重启眼镜一次：/vendor 自动回 ro，UI 由 init 正常拉起")

    pids = dev.get_pids()
    svc = dev.init_svc()
    if pids and svc != "running":
        warn("当前 UI 是手工启动的（init.svc.dji_glasses=%s）；"
             "重启眼镜可恢复官方 UI" % (svc or "?"))
    warn("%s 目前仍是 rw（脚本不强行 remount ro），重启后自动回 ro；"
         "不要在 /vendor 有改动时升级固件" % VENDOR_DIR)
    if MODE == MODE_ENC:
        warn("眼镜自身录制 / 即录即回放必须保持关闭，否则第二个 vc8000e 会撞崩 UI")
    else:
        info("videoout 模式是只读消费者：录制开着也能取流（实测 2026-12-11）")
    warn("4444 是无认证 root shell，同网段可拿 uid=0；用完重启眼镜即清")


# ---------------------------------------------------------------------------
# --check：只读体检 + 打印计划
# ---------------------------------------------------------------------------


def _check_plan(actions: list[str]) -> None:
    if not actions:
        plan("无需任何改动：python n3_start.py 会快速通过（幂等）")
        return
    plan("python n3_start.py 将依次执行：")
    for i, act in enumerate(actions, 1):
        plan("  %d) %s" % (i, act))


def do_check(dev: Device, args) -> int:
    info("--check 只读体检：不改设备、不 remount、不 setprop")
    actions: list[str] = []

    # 1 枚举
    step(1, "设备枚举（libusb0 找 2ca3:0020）")
    nodes = enumerate_n3(5.0)
    if nodes is None:
        err("没有枚举到 2ca3:0020（PC 模式）")
        err(_ENUM_HINT)
        return 2
    ok("libusb0 枚举到 %d 个 2ca3:0020 节点（MI_04 = DUML）" % len(nodes))

    # 2 网络
    step(2, "RNDIS 网络 / %s:%d" % (HOST, SHELL_PORT))
    st = dev.port_status(SHELL_PORT)
    net_ok, ev_port, ev_st = dev.probe_network()
    if st == "open":
        ok("%s 可达，4444 shell 已在监听" % HOST)
    elif net_ok:
        warn("%s 网络层可达（证据端口 %d:%s），但 4444 未监听 → 运行时会先起 "
             "root shell" % (HOST, ev_port, ev_st))
        actions.append("起 4444 root shell（run_rce.py --shell --send --yes）")
    else:
        warn("%s 不可达（4444=%s，备用端口也无响应）→ 运行时会先做 rndis0 复位"
             "（12 §4.2）" % (HOST, st))
        actions.append("RCE 复位 rndis0（ifconfig down/up + 重设 IP）")
        actions.append("起 4444 root shell")

    # 3 shell（起不来就不做设备侧只读检查）
    step(3, "root shell（4444）")
    if st != "open":
        warn("4444 未监听 → 无法读取设备侧状态（--check 不启动 shell）")
        _check_plan(actions)
        return 0
    try:
        uid_line = dev.sh_out("id", timeout=15).strip()
        ok("shell 可用：%s" % (uid_line or "(无输出)"))
    except N3Error as exc:
        warn("4444 能连但执行失败：%s" % exc)
        return 0

    # 3b 启动模式（充电启动模式下 UI/媒体栈不会启动，全流程会以退出码 8 拒绝）
    _p("[step 3b/%d] 启动模式（bootmode）" % TOTAL_STEPS)
    bm = read_bootmode(dev)
    if bm == "1":
        warn("bootmode=1（充电启动模式）→ 固件不启动 UI/媒体栈，全流程会拒绝"
             "（退出码 8）：拔 USB、按键开机、UI 起来后再插线")
        actions.append("拔 USB → 长按电源开机 → UI 起来后再插线")
    elif bm is None:
        info("读不到 %s，跳过启动模式检查" % BOOTMODE_PATH)
    else:
        ok("bootmode=%s（正常）" % bm)

    # 4 目录
    step(4, "设备侧目录 %s" % TMP_DIR)
    if dev.exists(TMP_DIR):
        ok("%s 已存在" % TMP_DIR)
    else:
        warn("%s 不存在 → 运行时会 mkdir -p" % TMP_DIR)
        actions.append("mkdir -p %s" % TMP_DIR)

    # 5 文件
    step(5, "mod 文件：本地 / %s / %s md5" % (STAGE_DIR, VENDOR_DIR))
    all_vendor_ok = True
    for name, src in MOD_SOURCES:
        if not os.path.isfile(src):
            err("本地源文件缺失：%s（见 n3env.mod_hint）" % name)
            for line in n3env.mod_hint(name).splitlines()[1:]:
                info(line)
            all_vendor_ok = False
            continue
        lmd5 = local_md5(src)
        vmd5 = dev.md5(VENDOR_DIR + "/" + name)
        bmd5 = dev.md5(STAGE_DIR + "/" + name)
        v_ok = vmd5 == lmd5
        b_ok = bmd5 == lmd5
        all_vendor_ok = all_vendor_ok and v_ok
        info("%s（本地 %s，%s）" % (name, lmd5[:8] + "…",
                                   human_kb(os.path.getsize(src))))
        if v_ok:
            ok("  /vendor 一致（%s…）" % (vmd5 or "")[:8])
        else:
            warn("  /vendor 不一致或缺失（%s）→ 运行时会部署"
                 % ((vmd5 or "缺失")[:8]))
            actions.append("上传/部署 %s 到 /vendor" % name)
        if b_ok:
            ok("  %s 一致（跳过上传）" % STAGE_DIR)
        elif not v_ok:
            info("  %s 也需要上传（base64 分块，每块 8000 字符）" % STAGE_DIR)

    # 6 部署环境
    step(6, "部署环境（%s）" % VENDOR_DIR)
    mount_out = dev.sh_out("mount | grep ' /vendor '", timeout=20).strip()
    if " rw" in mount_out or "(rw" in mount_out:
        info("%s 当前已 rw（部署后脚本不会强行改回 ro）" % VENDOR_DIR)
    else:
        info("%s 当前 ro（部署时会 remount rw）" % VENDOR_DIR)
    cur_list = dev.cat(MODS_LIST_PATH).strip()
    if cur_list == MODS_LIST_CONTENT:
        ok("%s 已正确（%s）" % (MODS_LIST_PATH, MODS_LIST_CONTENT))
    else:
        warn("%s 缺失或内容不对（当前 %r）→ 运行时会重写"
             % (MODS_LIST_PATH, cur_list))
        actions.append("写 %s" % MODS_LIST_PATH)

    # 7 UI / mod
    step(7, "UI 与 mod 加载状态")
    pids = dev.get_pids()
    svc = dev.init_svc()
    has_mod = dev.ui_has_mod(os.path.basename(MODS_LIST_CONTENT))
    loaded = dev.mod_log_loaded()
    port_now = dev.stream_listening()
    if pids:
        ok("dji_glasses pid=%s（init.svc=%s）"
           % (" ".join(map(str, pids)), svc or "?"))
    else:
        warn("dji_glasses 没在跑（init.svc=%s）→ 运行时会拉起 UI" % (svc or "?"))
        actions.append("用 LD_PRELOAD=/vendor/n3mods.so 重启 UI")
    if has_mod:
        ok("UI 进程 maps 含 /vendor/n3mods.so → 已带 mod，不必重启")
    elif port_now:
        ok("%d 在监听 → 视为 UI 已带 mod" % STREAM_PORT)
    else:
        warn("UI 未加载 /vendor/n3mods.so → 运行时会 ctl.stop + 重启 UI")
        actions.append("ctl.stop dji_glasses 并用 LD_PRELOAD 重启 UI")
        if pids and svc != "running":
            info("注意：当前 UI 是手工启动的（init.svc=%s）；脚本会 ctl.stop 后"
                 "用 kill -9 清干净，再单实例重启（实测可行）" % (svc or "?"))
    if loaded and (has_mod or port_now):
        ok("n3mods.log 最近有 loaded %s" % MODS_LIST_CONTENT)
    elif loaded:
        info("n3mods.log 里的 loaded 是上一轮 UI 的历史记录（当前 UI 未带 mod）")
    else:
        warn("n3mods.log 未见 loaded %s → mod 可能没加载" % MODS_LIST_CONTENT)
        actions.append("重启 UI 后再校验 n3mods.log")

    # 7b 录制/编码器占用（只读；决定第 7 步会不会被预检拒绝）
    _p("[step 7b/%d] 录制/编码器占用（Graph1 → vc8000e）" % TOTAL_STEPS)
    if MODE == MODE_VIDEOOUT:
        info("videoout 模式不打开编码器 → 不需要关录制（Graph1 状态仅供参考）")
        info("Graph1 当前%s产帧" % ("在" if vendor_encoder_busy(dev) else "未"))
    elif vendor_encoder_busy(dev):
        warn("Graph1 正在产帧（录制/即录即回放开着）→ 全流程会在重启 UI 前拒绝"
             "（退出码 7），设备状态不会改变")
        actions.append("先在眼镜菜单里关掉 录制/即录即回放")
    else:
        ok("Graph1 未产帧（录制/即录即放已关，或本来就没有产帧日志）")

    # 8 布防
    step(8, "布防状态（marker / %d）" % STREAM_PORT)
    if port_now:
        ok("%d 已在监听" % STREAM_PORT)
    else:
        warn("%d 未监听 → 运行时会布防" % STREAM_PORT)
        actions.append("布防（%s）" % ("app-liveview 产流 + touch videoout_on"
                                       if MODE == MODE_VIDEOOUT
                                       else "码率 %d + test.applv.* + touch encstream_on"
                                       % args.bitrate))
    if MODE == MODE_VIDEOOUT:
        info("videoout：只读已编码流，不需要码率设置")
        info("videoout_on marker = %s" % ("存在" if dev.exists(VOUT_ON) else "缺失"))
        lv = dev.sh_out("logcat -d 2>/dev/null | grep -c 'stream statistic'",
                        timeout=15).strip()
        info("app-liveview 产流统计行数 = %s（0 表示没有图传/管线没跑）" % (lv or "0"))
    else:
        cur_bitrate = dev.cat(ENC_BITRATE).strip()
        marker = dev.exists(ENC_ON)
        info("码率文件 = %s bps（本次目标 %d Mbps = %d bps）"
             % (cur_bitrate or "缺失", args.bitrate, args.bitrate * 1_000_000))
        info("encstream_on marker = %s" % ("存在" if marker else "缺失"))
        if cur_bitrate and cur_bitrate != str(args.bitrate * 1_000_000):
            warn("码率文件与 --bitrate 不同（mod 读 bps）：运行时会写 %d bps"
                 % (args.bitrate * 1_000_000))

    # 9 计划
    step(9, "体检结论 / 执行计划")
    _check_plan(actions)
    return 0


# ---------------------------------------------------------------------------
# 全流程
# ---------------------------------------------------------------------------


def run_arm_only(dev: Device, args, t0: float) -> int:
    """--arm-only：停 UI → 删锁/状态文件 → 带 preload 单实例起 UI → 布防。

    不传文件（/vendor 里必须是已部署的最新 mod）。PC 端
    ``n3_vcam.py`` 的 ``--rearm-cmd``（默认已是 `sys.executable` + 绝对路径）用它做
    断流自愈：mod 的 worker 线程一旦因 stale lock 退出，只有重启 UI 能恢复。
    """
    # 1 枚举
    step(1, "设备枚举（libusb0 找 2ca3:0020）")
    nodes = enumerate_n3(15.0)
    if nodes is None:
        err("没有枚举到 2ca3:0020（PC 模式），无法继续")
        err(_ENUM_HINT)
        return 2
    ok("libusb0 枚举到 %d 个 2ca3:0020 节点（MI_04 = DUML）" % len(nodes))

    # 2/3 网络 + shell
    ensure_network_and_shell(dev)
    ensure_normal_bootmode(dev)

    # 4 目录（arm 的状态文件都在 /data/local/tmp）
    ensure_tmp_dir(dev)

    # 5 只校验，不传输
    step(5, "mod 文件（--arm-only 不重传，只校验 %s）" % VENDOR_DIR)
    verify_mods_deployed(dev)

    # 7 重启 UI
    step(7, "重启 UI 加载 mod（停 UI → 删锁 → 带 preload 起 UI，12 §7.4）")
    mod_leaf = os.path.basename(MODS_LIST_CONTENT)
    port_now = dev.stream_listening()
    if port_now and not args.force and dev.ui_has_mod(mod_leaf):
        ok("%d 已在监听 + UI 里是 %s，跳过重启 UI（幂等；--force 可强制重布防）"
           % (STREAM_PORT, mod_leaf))
    else:
        restart_ui(dev, check_recorder=not args.skip_recorder_check)

    # 8 布防
    arm(dev, args.bitrate, args.force)

    # 9 收尾
    summary(dev, args, t0)
    return 0


def run_full(dev: Device, args, t0: float) -> int:
    # 1 枚举
    step(1, "设备枚举（libusb0 找 2ca3:0020）")
    nodes = enumerate_n3(15.0)
    if nodes is None:
        err("没有枚举到 2ca3:0020（PC 模式），无法继续")
        err(_ENUM_HINT)
        return 2
    ok("libusb0 枚举到 %d 个 2ca3:0020 节点（MI_04 = DUML）" % len(nodes))

    # 2/3 网络 + shell
    ensure_network_and_shell(dev)
    ensure_normal_bootmode(dev)

    # 4 目录
    ensure_tmp_dir(dev)

    # 5/6 传 + 部署
    changed = ensure_mods(dev, args.force)

    # 7 重启 UI
    step(7, "重启 UI 加载 mod（ctl.stop + LD_PRELOAD，12 §7.4）")
    # 必须按"当前模式的 .so"判断：切到 videoout 时，旧 UI 的 maps 里只有 loader +
    # n3encstream.so，如果只看 loader 就会误判"已带 mod"而跳过重启（实测踩过）。
    mod_leaf = os.path.basename(MODS_LIST_CONTENT)
    ui_mod = dev.ui_has_mod(mod_leaf)
    port_now = dev.stream_listening()
    if args.no_restart_ui:
        warn("--no-restart-ui：跳过重启 UI（要求 UI 已带 %s）" % mod_leaf)
        if not (ui_mod or port_now):
            warn("当前 UI 未加载 %s，%d 很可能起不来（第 8 步会失败）"
                 % (mod_leaf, STREAM_PORT))
    elif args.force or changed or not (ui_mod or port_now):
        if args.force:
            info("--force：强制重启 UI")
        elif changed:
            info("/vendor 有文件更新，必须重启 UI 才生效")
        elif not ui_mod:
            info("当前 UI 里没有 %s（可能是另一条路线带的 mod）→ 重启 UI" % mod_leaf)
        restart_ui(dev, check_recorder=not args.skip_recorder_check)
    else:
        pids = " ".join(map(str, dev.get_pids())) or "无"
        ok("当前 UI（pid %s）已带 %s，%d %s，跳过重启（--force 可强制）"
           % (pids, mod_leaf, STREAM_PORT, "在监听" if port_now else "未监听"))

    # 8 布防
    arm(dev, args.bitrate, args.force)

    # 9 收尾
    summary(dev, args, t0)
    return 0


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="n3_start.py",
        description=(
            "DJI Goggles N3 一键启动：部署 mod → 重启 UI → 布防 → TCP 5573 "
            "（幂等；验收标准见 13 §9.2）"
        ),
        epilog=(
            "示例：python n3_start.py --check / python n3_start.py "
            "/ python n3_start.py --force --bitrate 60"
        ),
    )
    ap.add_argument("--check", action="store_true",
                    help="只体检 + 打印计划，不改设备（只读）")
    ap.add_argument("--force", action="store_true",
                    help="强制重传/重部署/重启 UI（忽略 md5 与 maps 跳过判断）")
    ap.add_argument("--arm-only", action="store_true",
                    help="只做 停 UI→删锁→带 preload 起 UI→布防，不传文件"
                         "（供 n3_vcam.py --rearm-cmd 断流自愈）")
    ap.add_argument("--bitrate", type=int, default=DEFAULT_BITRATE,
                    help="目标码率 Mbps（默认 %d）" % DEFAULT_BITRATE)
    ap.add_argument("--no-restart-ui", action="store_true",
                    help="不重启 UI，只做部署与布防（UI 必须已带 mod）")
    ap.add_argument("--skip-recorder-check", action="store_true",
                    help="跳过 Graph1 预检（默认会在重启 UI 前检查眼镜是否在录制；"
                         "录制会抢占 vc8000e 并把 UI 带崩）")
    ap.add_argument("--arm-then-liveview", action="store_true",
                    help="A 模式实验：先 touch marker 占住 reader，再启动 app-liveview"
                         "（默认是先起 liveview 再 arm；用于定位写回通道被抢的问题）")
    ap.add_argument("--mode", choices=[MODE_ENC, MODE_VIDEOOUT], default=MODE_VIDEOOUT,
                    help="设备端路线（默认 videoout=B：读已编码流→5571，10–15 Mbps，"
                         "可与录制共存）；encstream=A（第二个编码器→5573，高码率，需关录制，"
                         "本机实测拿不到帧）")
    ap.add_argument("--port", type=int, default=0,
                    help="覆盖取流端口（默认 A=5573 / B=5571）")
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    args = _build_parser().parse_args(argv)
    if args.bitrate < 1 or args.bitrate > 500:
        _build_parser().error("--bitrate 必须在 1–500 之间")
    set_mode(args.mode, args.port or None)
    global ARM_ORDER
    ARM_ORDER = "arm_first" if args.arm_then_liveview else "liveview_first"

    t0 = time.monotonic()
    _p("=" * 72)
    _p("n3_start.py — DJI Goggles N3 一键启动（部署 mod → 重启 UI → 布防 → %d）"
       % STREAM_PORT)
    _p("文档：12-技术路径全解.md §3/§4.2/§7；13-PC端推流与虚拟摄像头.md §9.2")
    _p("设备端路线：%s" % ("B / videoout（读已编码流，10 Mbps，可与录制共存）"
                          if MODE == MODE_VIDEOOUT
                          else "A / encstream（第二个编码器，高码率，需关录制）"))
    _p("执行模式：%s" % ("只读体检（--check）" if args.check
                        else ("仅布防（--arm-only）" if args.arm_only
                              else ("强制（--force）" if args.force
                                    else "全流程（幂等）"))))
    _p("=" * 72)

    dev = Device()
    try:
        if args.check:
            return do_check(dev, args)
        if args.arm_only:
            return run_arm_only(dev, args, t0)
        return run_full(dev, args, t0)
    except N3Error as exc:
        _p("")
        err(str(exc))
        err("退出码 %d（0 成功 / 2 没枚举 / 3 网络或 shell / 4 UI 需人工重启 / "
            "5 mod 没加载 / 6 布防失败 / 7 录制占用编码器 / 8 充电启动模式）"
            % exc.code)
        return exc.code
    except KeyboardInterrupt:
        warn("被用户中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
