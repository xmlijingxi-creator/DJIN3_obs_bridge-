# SPDX-License-Identifier: AGPL-3.0-or-later
"""RNDIS 网卡发现与 IP 配置。

为什么要单独一个模块：
* 眼镜在 192.168.60.2，PC 必须有 192.168.60.1/24 才能互通；
* 插拔 USB 后 Windows 常常把这块 `Remote NDIS` 网卡重新枚举成"无 IP"（APIPA 169.254.x.x），
  此时 `netsh` 是唯一的修法；
* 而改 IP **需要管理员**：普通权限调用会失败，所以这里区分"能发现"和"能修改"两件事 ——
  发现走注册表（不需要权限），修改走 `netsh`（需要提升，用 UAC 拿）。

网卡发现刻意**不依赖系统语言/网卡别名**：按驱动描述里的 `RNDIS` / `DJI` / `USB Ethernet`
排序，连接名（"以太网 3"之类）只用于最后写命令。
"""
from __future__ import annotations

import ctypes
import os
import re
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

TARGET_IP = "192.168.60.1"
TARGET_MASK = "255.255.255.0"
DEVICE_IP = "192.168.60.2"

PATTERNS = [
    (re.compile(r"remote\s*ndis|rndis", re.I), 0),
    (re.compile(r"\bdji\b", re.I), 1),
    (re.compile(r"usb\s*(ethernet|ncm)", re.I), 2),
]

_CLASS_NET = (r"SYSTEM\CurrentControlSet\Control\Class"
              r"\{4D36E972-E325-11CE-BFC1-08002BE10318}")
_CTRL_NET = (r"SYSTEM\CurrentControlSet\Control\Network"
             r"\{4D36E972-E325-11CE-BFC1-08002BE10318}")
_TCPIP = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
_KEY_READ = 0x20019


@dataclass
class Adapter:
    guid: str
    name: str            # 连接名（netsh 用它）
    description: str
    ipv4: list[str]
    rank: int

    @property
    def summary(self) -> str:
        ips = ",".join(self.ipv4) or "无 IP"
        return f"{self.name} ({self.description}) [{ips}]"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:                                          # noqa: BLE001
        return False


def mask_to_prefix(mask: str) -> int | None:
    """255.255.255.0 → 24；非连续掩码（如 255.0.255.0）返回 None。"""
    try:
        parts = [int(p) for p in mask.split(".")]
    except (ValueError, AttributeError):
        return None
    if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
        return None
    value = 0
    for p in parts:
        value = (value << 8) | p
    ones = bin(value).count("1")
    expected = ((1 << 32) - 1) ^ ((1 << (32 - ones)) - 1) if ones else 0
    return ones if value == expected else None


def route_source(host: str = DEVICE_IP) -> str | None:
    """本机到眼镜的源地址。UDP connect 不发包，只让内核选路 —— 无副作用。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def link_ready() -> bool:
    """到 192.168.60.2 的路由源地址已经落在 192.168.60.0/24 里。"""
    src = route_source()
    return bool(src) and src.startswith("192.168.60.")


def _rank(desc: str) -> int | None:
    best = None
    for rx, weight in PATTERNS:
        if rx.search(desc or ""):
            best = weight if best is None else min(best, weight)
    return best


def _adapters_from_registry() -> list[dict]:
    try:
        import winreg
    except ImportError:
        return []
    out: list[dict] = []
    hklm = winreg.HKEY_LOCAL_MACHINE
    try:
        klass = winreg.OpenKey(hklm, _CLASS_NET, 0, _KEY_READ | winreg.KEY_WOW64_64KEY)
    except OSError:
        return []
    try:
        for i in range(winreg.QueryInfoKey(klass)[0]):
            key = winreg.EnumKey(klass, i)
            if not key.isdigit():
                continue
            try:
                sub = winreg.OpenKey(klass, key, 0, _KEY_READ | winreg.KEY_WOW64_64KEY)
                desc = str(winreg.QueryValueEx(sub, "DriverDesc")[0])
                guid = str(winreg.QueryValueEx(sub, "NetCfgInstanceId")[0])
            except OSError:
                continue
            name = ""
            try:
                conn = winreg.OpenKey(hklm, _CTRL_NET + "\\" + guid + "\\Connection",
                                      0, _KEY_READ | winreg.KEY_WOW64_64KEY)
                name = str(winreg.QueryValueEx(conn, "Name")[0])
            except OSError:
                pass
            ips: list[str] = []
            try:
                t = winreg.OpenKey(hklm, _TCPIP + "\\" + guid, 0,
                                   _KEY_READ | winreg.KEY_WOW64_64KEY)
                dhcp = int(winreg.QueryValueEx(t, "EnableDHCP")[0]) == 1
                if dhcp:
                    addr = str(winreg.QueryValueEx(t, "DhcpIPAddress")[0])
                else:
                    addr = str(winreg.QueryValueEx(t, "IPAddress")[0][0])
                if addr and addr != "0.0.0.0":
                    ips.append(addr)
            except (OSError, IndexError, TypeError):
                pass
            out.append({"guid": guid, "name": name, "description": desc, "ipv4": ips})
    finally:
        try:
            winreg.CloseKey(klass)
        except OSError:
            pass
    return out


def candidates() -> list[Adapter]:
    """RNDIS 候选网卡，按匹配优先级从高到低。"""
    scored: list[Adapter] = []
    for a in _adapters_from_registry():
        rank = _rank(a["description"])
        if rank is None:
            continue
        scored.append(Adapter(a["guid"], a["name"], a["description"],
                              a["ipv4"], rank))
    scored.sort(key=lambda x: (x.rank, x.name))
    return scored


def _netsh_bytes(args: list[str]) -> tuple[int, bytes]:
    try:
        r = subprocess.run(["netsh"] + args, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc).encode()
    return r.returncode, (r.stdout or b"") + (r.stderr or b"")


def _decode(raw: bytes, hint: str = "") -> str:
    """netsh 的输出编码取决于控制台代码页（65001 时是 UTF-8，936 时是 GBK）。

    所以先按 UTF-8 解、失败或"解出来找不到关键词"再按 mbcs 解 —— 不能写死。
    """
    for enc in ("utf-8", "mbcs"):
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if not hint or hint in text:
            return text
    return raw.decode("utf-8", "replace")


def _netsh(args: list[str]) -> tuple[int, str]:
    rc, raw = _netsh_bytes(args)
    return rc, _decode(raw).strip()


def current_ipv4(name: str) -> str:
    """网卡当前的 IPv4（从 netsh 读，**不需要管理员**）。

    为什么不用注册表：适配器是"DHCP 关闭 + APIPA"时，169.254.x 是运行时
    IPv4LL 自动配的，注册表里往往是空的 —— 只有 netsh 看得到真实地址。
    这里不匹配本地化的标签，只按接口块取第一个 IPv4，换语言也不受影响。
    """
    rc, raw = _netsh_bytes(["interface", "ipv4", "show", "addresses"])
    if rc != 0 or not raw:
        return ""
    out = _decode(raw, name)
    for chunk in re.split(r"\r?\n\s*\r?\n", out):
        if name and name in chunk:
            m = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", chunk)
            if m:
                return m.group(1)
    return ""


def set_static(name: str, ip: str = TARGET_IP, mask: str = TARGET_MASK,
               store: str = "persistent") -> tuple[int, str]:
    """配置静态 IP。**需要管理员**。

    用 `name=... source=static address=... mask=...` 这种显式写法（老的
    `name=X static IP MASK` 形式在部分系统上会报 "syntax is incorrect"）。
    store=persistent 会写进注册表：**拔插 USB / 重启后不用再配**，这正是
    反复"无 IP"的根治办法；想还原用 clear()。
    """
    return _netsh(["interface", "ipv4", "set", "address",
                   "name=" + name, "source=static", "address=" + ip,
                   "mask=" + mask, "store=" + store])


def clear(name: str, store: str = "persistent") -> tuple[int, str]:
    return _netsh(["interface", "ipv4", "set", "address",
                   "name=" + name, "source=dhcp", "store=" + store])


def plan_command(name: str) -> str:
    """给用户手抄的命令（或粘到管理员 PowerShell 里）。"""
    return (f'netsh interface ipv4 set address name="{name}" '
            f'source=static address={TARGET_IP} mask={TARGET_MASK} '
            f'store=persistent')


def run_elevated(argv: list[str], timeout: int = 300) -> tuple[bool, str]:
    """以管理员身份重跑本程序（`python -m n3tui <argv>`）。UAC 会弹窗。

    返回 (是否成功发起, 说明)。用户点"否"也算失败，如实返回。
    """
    import sys

    py = sys.executable
    root = str(Path(__file__).resolve().parent.parent)
    args = ",".join("'" + a.replace("'", "''") + "'" for a in argv)
    inner = (f"Start-Process -Verb RunAs -Wait -WindowStyle Hidden "
             f"-FilePath '{py}' "
             f"-ArgumentList '-m','n3tui',{args} "
             f"-WorkingDirectory '{root}'")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                            "-Command", inner],
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if r.returncode != 0:
        msg = ((r.stderr or "") + (r.stdout or "")).strip()
        if "canceled" in msg.lower() or "取消" in msg:
            return False, "UAC 被取消"
        return False, msg or f"powershell rc={r.returncode}"
    return True, "已提权执行"


def elevate_and_set(name: str, project_root: str) -> tuple[bool, str]:
    """通过 UAC 提权，让本程序以管理员身份跑 `--set-ip`。

    返回 (是否成功发起, 说明)。用户在 UAC 里点"否"就是失败，这里如实返回。
    """
    return run_elevated(["--set-ip", name])
