# SPDX-License-Identifier: AGPL-3.0-or-later
"""只读探测：找到 tools 目录、看本机依赖、看设备在不在。

**所有探测都必须是无副作用的**。特别注意一条硬约束：

    绝不 socket-connect 5571/5573 来"看端口通不通"。

眼镜上的 mod 一次只服务一个客户端，并且不会踢掉半死连接。connect 完立刻 close
会留下一个 ESTABLISHED 僵尸 client（Send-Q 一直涨），把真正的取流方（中继 / OBS）
堵死。所以这里的 `stream_port_state` 一律返回 "unknown"，只有通过 4444 上的
netstat 才可能拿到真实状态（那是 gsh.py 的活，由『查端口/残留』做）。
"""
from __future__ import annotations

import os
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import winpath

DEVICE_HOST = "192.168.60.2"
LOCAL_GW = "192.168.60.1"
SHELL_PORT = 4444

REQUIRED_SCRIPTS = ("n3env.py", "n3_start.py", "n3_relay.py", "doctor.py",
                    "gsh.py", "run_rce.py", "dji_usb.py")
# 精简版不含这三个（提权/写设备），缺了不算问题
FULL_ONLY_SCRIPTS = ("n3_start.py", "gsh.py", "run_rce.py")
REQUIRED_MODS = ("n3mods.so", "n3videoout.so")


def required_scripts() -> tuple[str, ...]:
    """当前模式要求哪些脚本齐备。精简版只要看链路和出流那几个。"""
    try:
        from . import content

        if content.is_lite():
            return tuple(n for n in REQUIRED_SCRIPTS if n not in FULL_ONLY_SCRIPTS)
    except Exception:                                          # noqa: BLE001
        pass
    return REQUIRED_SCRIPTS


# ---------------------------------------------------------------------------
# 找 tools 目录
# ---------------------------------------------------------------------------


def _looks_like_tools(path: Path) -> bool:
    """能当 tools 目录用吗：两个核心模块在就算（精简版没有 n3_start.py）。"""
    try:
        return path.is_dir() and all((path / n).is_file() for n in
                                     ("n3env.py", "dji_usb.py"))
    except OSError:
        return False


def find_tools(explicit: str = "") -> tuple[Path | None, list[str]]:
    """按优先级找 n3-b-mini/tools，返回 (目录, 尝试过的候选)。"""
    tried: list[str] = []
    env = explicit or os.environ.get("N3_TOOLS", "")
    cands: list[Path] = []
    if env:
        cands.append(Path(env).expanduser())
    here = Path(__file__).resolve().parent.parent          # 项目根
    cwd = Path.cwd()
    for base in (here, cwd):
        cands += [
            base / "vendor" / "n3-b-mini" / "tools",       # n3-suite 的布局
            base / "vendor" / "n3b" / "tools",
            base / "n3-b-mini" / "tools",
            base / "tools",
            base.parent / "n3-b-mini" / "tools",
            base.parent / "tools",
            base.parent / "vendor" / "n3-b-mini" / "tools",
            base.parent / "DJI_N3" / "tools",
        ]
    # 往上爬 3 层再找一遍（项目可能被放在仓库任意深度下）
    for base in (here, cwd):
        p = base
        for _ in range(3):
            p = p.parent
            cands += [p / "vendor" / "n3-b-mini" / "tools",
                      p / "n3-b-mini" / "tools", p / "tools"]
    seen: set[str] = set()
    for c in cands:
        try:
            key = str(c.resolve())
        except OSError:
            key = str(c)
        if key in seen:
            continue
        seen.add(key)
        tried.append(key)
        if _looks_like_tools(c):
            return c, tried
    return None, tried


# ---------------------------------------------------------------------------
# 探测结果
# ---------------------------------------------------------------------------


@dataclass
class Probe:
    tools_dir: Path | None = None
    tools_tried: list[str] = field(default_factory=list)
    missing_scripts: list[str] = field(default_factory=list)
    py_version: str = ""
    py_64: bool = False
    ffmpeg: str | None = None
    ffprobe: str | None = None
    cuvid: bool = False
    mods: dict[str, bool] = field(default_factory=dict)
    usb_nodes: int = 0
    usb_error: str = ""
    rndis_local: bool = False
    shell_open: bool = False
    rndis_name: str = ""
    rndis_ip: str = ""
    stream_port_state: str = "unknown"
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.tools_dir) and not self.missing_scripts

    def _rndis_label(self) -> str:
        """状态条上的 RNDIS 值：说清"有没有网卡 / 拿到什么地址"。"""
        if self.rndis_local:
            return f"{LOCAL_GW} 已配"
        if self.rndis_ip:
            if self.rndis_ip.startswith("169.254."):
                return f"{self.rndis_ip} (APIPA)"
            return self.rndis_ip
        if self.rndis_name:
            return f"{self.rndis_name} 无 IP"
        return "无"

    @property
    def rndis_hint(self) -> str:
        """给 notice 行用的一句话建议（越短越好，长解释在帮助页）。"""
        if self.rndis_local:
            return ""
        if self.rndis_ip.startswith("169.254."):
            return f"RNDIS 是 APIPA（{self.rndis_ip}）：跑『配置网卡 IP』配 192.168.60.1"
        if self.rndis_name:
            return f"RNDIS『{self.rndis_name}』没有 IP：跑『配置网卡 IP』"
        return "没找到 RNDIS 网卡：插线 / 开 PC-OTG / 拔插 USB"

    @property
    def tools_name(self) -> str:
        """只显示最后两级目录，够认出是哪个仓库。"""
        if not self.tools_dir:
            return "未找到 tools"
        parts = self.tools_dir.parts
        return "\\".join(parts[-2:]) if len(parts) >= 2 else str(self.tools_dir)

    def badges(self, stream_port: int) -> list[tuple[str, str, str]]:
        """给状态条用：(标签, 值, 色调)。"""
        out: list[tuple[str, str, str]] = []
        out.append(("设备", f"2ca3:0020 x{self.usb_nodes}" if self.usb_nodes
                    else "未枚举", "ok" if self.usb_nodes else "warn"))
        out.append(("RNDIS", self._rndis_label(),
                    "ok" if self.rndis_local else "warn"))
        out.append(("4444", "开着" if self.shell_open else "未开",
                    "ok" if self.shell_open else "dim"))
        out.append(("ffmpeg", "ok" if self.ffmpeg else "缺失",
                    "ok" if self.ffmpeg else "warn"))
        have = sum(1 for v in self.mods.values() if v)
        want = len(REQUIRED_MODS)
        out.append(("载荷", f"{have}/{want}", "ok" if have >= want else "err"))
        out.append((str(stream_port), "未知" if self.stream_port_state == "unknown"
                    else self.stream_port_state,
                    "dim" if self.stream_port_state == "unknown" else "ok"))
        return out


def reset_exe_cache(tools: Path | None) -> None:
    """清掉 n3env 的 `_EXE_CACHE`。

    n3env.find_exe() 会把结果（包括"没找到"=None）缓存在模块级字典里，进程内不再重查。
    于是"先探测→再装 ffmpeg→再探测"永远还是旧结论。每次要重新探测前必须清一遍。
    """
    try:
        if tools is not None and str(tools) not in sys.path:
            sys.path.insert(0, str(tools))
        import n3env  # type: ignore

        cache = getattr(n3env, "_EXE_CACHE", None)
        if isinstance(cache, dict):
            cache.clear()
    except Exception:                                          # noqa: BLE001
        pass


def resolve_ffmpeg(tools: Path | None) -> tuple[str | None, str]:
    """找 ffmpeg 的**唯一**入口，返回 (路径, 来源)。

    环境准备和离线自检必须走同一个函数——否则会出现"这边找得到、那边找不到"。
    顺序：
      1. n3env（N3_FFMPEG → PATH → 仓库内 → imageio → 常见目录 → winget）
      2. 注册表 PATH 里的目录（进程 PATH 可能是旧快照，装完没重开终端就看不到）
      3. shutil.which
    """
    if tools is not None:
        try:
            if str(tools) not in sys.path:
                sys.path.insert(0, str(tools))
            import n3env  # type: ignore

            reset_exe_cache(tools)
            p = n3env.find_ffmpeg()
            if p:
                return p, "n3env"
        except Exception:                                      # noqa: BLE001
            pass

    hit = scan_dirs_for_ffmpeg(winpath.merged_dirs())
    if hit:
        return hit, "注册表 PATH"

    import shutil

    w = shutil.which("ffmpeg")
    if w:
        ok, _why = validate_exe(w)
        if ok:
            return w, "which"
    return None, ""


def _probe_ffmpeg(tools: Path) -> tuple[str | None, str | None, bool, list[str]]:
    """复用 n3-b-mini 自己的 n3env.py 来探测，但每一步都单独兜住异常。

    历史坑：`has_decoder` / `find_ffprobe` 任意一步抛异常，整个函数就返回 None，
    于是"ffmpeg 明明找到了"却被报成没找到。这里把"找到 ffmpeg"和"附加信息"解耦。
    """
    notes: list[str] = []
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    try:
        import n3env  # type: ignore
    except Exception as exc:                                   # noqa: BLE001
        return None, None, False, [f"无法 import n3env：{exc}"]

    ff, source = resolve_ffmpeg(tools)
    if ff and source != "n3env":
        notes.append(f"ffmpeg 来自{source}（n3env 的 PATH 里没有；"
                     f"注册表比进程 PATH 多 {len(winpath.extra_dirs())} 个目录）")
        winpath.refresh_process_path()
    if not ff:
        notes.append(
            "没找到 ffmpeg：查了 %d 个 PATH 目录（含注册表里进程看不到的 %d 个）"
            % (len(winpath.merged_dirs()), len(winpath.extra_dirs())))
        return None, None, False, notes

    pr: str | None = None
    if ff:
        try:
            pr = n3env.find_ffprobe(ffmpeg_path=ff)
        except Exception as exc:                               # noqa: BLE001
            notes.append(f"ffprobe 探测失败（不影响出流）：{exc}")
    cuvid = False
    try:
        cuvid = n3env.has_decoder(ff, "h264_cuvid")
    except Exception as exc:                                   # noqa: BLE001
        notes.append(f"解码器探测失败（不影响出流）：{exc}")
    return ff, pr, cuvid, notes


def validate_exe(path: str, timeout: float = 10.0) -> tuple[bool, str]:
    """跑 `-version` 验证一个候选；返回 (可用, 失败原因)。"""
    import subprocess

    try:
        r = subprocess.run([path, "-version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if r.returncode != 0:
        head = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()[:1]
        return False, f"rc={r.returncode} {head[0] if head else ''}".strip()
    return True, ""


def scan_dirs_for_ffmpeg(dirs: list[str], timeout: float = 10.0) -> str | None:
    """在给定目录里找可用的 ffmpeg.exe / ffmpeg（纯函数，便于测试）。"""
    from pathlib import Path as _P

    for d in dirs:
        try:
            base = _P(d)
            if not base.is_dir():
                continue
        except OSError:
            continue
        for name in ("ffmpeg.exe", "ffmpeg"):
            cand = base / name
            try:
                if not cand.is_file():
                    continue
            except OSError:
                continue
            ok, _why = validate_exe(str(cand), timeout)
            if ok:
                return str(cand)
    return None


def usb_driver_state() -> dict:
    """读注册表判断眼镜各接口绑的是什么驱动（只读、不需要管理员、不需要 libusb）。

    正常的机器长这样（本机实测）：
        VID_2CA3&PID_0020        -> usbccgp          （复合设备父节点）
        ...&MI_00                -> usbrndis6        （RNDIS 网卡）
        ...&MI_02                -> USBSTOR          （存储）
        ...&MI_03 .. &MI_07      -> libusb0_device   （就是要绑的这 5 个）

    所以"自检说 usb 无驱动"= MI_03..MI_07 的 Service 不是 libusb0_device。
    """
    out: dict = {"present": False, "interfaces": {}, "libusb_ifaces": [],
                 "wrong": {}, "error": ""}
    if os.name != "nt":
        out["error"] = "非 Windows"
        return out
    try:
        import winreg
    except ImportError:
        out["error"] = "没有 winreg"
        return out

    want = {"MI_03", "MI_04", "MI_05", "MI_06", "MI_07"}
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                              r"SYSTEM\CurrentControlSet\Enum\USB")
    except OSError as exc:
        out["error"] = f"打不开 Enum\\USB：{exc}"
        return out

    with root:
        idx = 0
        while True:
            try:
                name = winreg.EnumKey(root, idx)
            except OSError:
                break
            idx += 1
            up = name.upper()
            if not up.startswith("VID_2CA3&PID_0020"):
                continue
            # 名字形如 VID_2CA3&PID_0020&MI_04，要取出 MI_04 这一段
            iface = "（父节点）"
            if "&MI_" in up:
                iface = "MI_" + up.split("&MI_", 1)[1][:2]
            try:
                with winreg.OpenKey(root, name) as dev:
                    inst = winreg.EnumKey(dev, 0)
                    with winreg.OpenKey(dev, inst) as ik:
                        try:
                            svc = str(winreg.QueryValueEx(ik, "Service")[0])
                        except OSError:
                            svc = ""
            except OSError:
                svc = ""
            out["present"] = True
            out["interfaces"][iface] = svc
            out.setdefault("hwids", {})[iface] = f"USB\\{up}"
            if iface.startswith("MI_"):
                if svc.lower() == "libusb0_device":
                    out["libusb_ifaces"].append(iface)
                elif iface in want:
                    out["wrong"][iface] = svc or "(无)"
    return out


def usb_driver_verdict(state: dict) -> tuple[str, str, str]:
    """把注册表状态翻成 (status, 详情, 下一步)。status 用 envcheck 的 ok/warn/fail。"""
    if state.get("error"):
        return "skip", f"查不到驱动状态：{state['error']}", ""
    if not state.get("present"):
        return ("warn", "Windows 没枚举到 2ca3:0020",
                "插线 + 眼镜里开『设置→关于→OTG 有线连接』；换根数据线试试")
    wrong = state.get("wrong") or {}
    if wrong:
        first = next(iter(wrong.items()))
        return ("fail", f"{first[0]} 绑的是 {first[1]}，不是 libusb0_device",
                "Zadig 里条目名是『…(Interface 3~7)』而不是 MI_04；"
                "要勾 Options→List All Devices")
    good = state.get("libusb_ifaces") or []
    if len(good) >= 5:
        return "ok", f"{len(good)} 个接口已绑 libusb0_device（MI_03~MI_07）", ""
    if not good:
        # 全新机器的典型状态：接口在，但一个都没被驱动认领
        return ("fail", "5 个接口都还没绑 libusb0_device（全新机器就是这样）",
                "Zadig：勾 Options→List All Devices，"
                "对 (Interface 3)~(Interface 7) 逐个 Replace Driver")
    return ("warn", f"只绑了 {len(good)}/5 个接口：{', '.join(good)}",
            "Zadig：把剩下的 (Interface N) 也绑上 libusb-win32")


def _probe_usb(tools: Path) -> tuple[int, str]:
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    try:
        import dji_usb  # type: ignore
    except Exception as exc:                                   # noqa: BLE001
        return 0, f"dji_usb 不可用：{exc}"
    try:
        nodes = dji_usb.list_devices()
    except Exception as exc:                                   # noqa: BLE001
        return 0, f"libusb0 枚举失败：{exc}"
    return len([n for n in nodes
                if n[0] == dji_usb.VID_DJI and n[1] == dji_usb.PID_GOGGLES_N3]), ""


def _probe_net(device_present: bool = True) -> tuple[bool, bool]:
    """(本机有 192.168.60.1, 设备 4444 在监听)。都不发数据。

    两条短路，避免"没插设备时每次探测都等超时"（曾让全套自检多花 8 秒）：
      * 本机没有 192.168.60.1 → 设备不可能可达；
      * 一个 USB 节点都没枚举到 → 更不可能有 4444。
    """
    local = False
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((LOCAL_GW, 0))
            local = True
        finally:
            s.close()
    except OSError:
        local = False
    if not local or not device_present:
        return local, False
    shell = False
    try:
        c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        c.settimeout(0.25)
        try:
            shell = c.connect_ex((DEVICE_HOST, SHELL_PORT)) == 0
        finally:
            c.close()
    except OSError:
        shell = False
    return local, shell


def probe(tools_dir: Path | None = None, deep: bool = True) -> Probe:
    p = Probe()
    p.py_version = sys.version.split()[0]
    p.py_64 = sys.maxsize > 2 ** 32

    if tools_dir is None:
        tools_dir, tried = find_tools()
        p.tools_tried = tried
    p.tools_dir = tools_dir

    if not tools_dir:
        p.notes.append("没找到 n3-b-mini/tools：用 --tools 或环境变量 N3_TOOLS 指过去")
        return p

    p.missing_scripts = [n for n in required_scripts() if not (tools_dir / n).is_file()]
    if p.missing_scripts:
        p.notes.append("tools 目录里缺脚本：" + ", ".join(p.missing_scripts))

    if deep:
        p.ffmpeg, p.ffprobe, p.cuvid, ff_notes = _probe_ffmpeg(tools_dir)
        p.notes += ff_notes
    p.usb_nodes, p.usb_error = _probe_usb(tools_dir)
    if p.usb_error:
        p.notes.append(p.usb_error)
    p.rndis_local, p.shell_open = _probe_net(device_present=p.usb_nodes > 0)
    _fill_rndis_detail(p)

    for name in REQUIRED_MODS:
        found = False
        for cand in (tools_dir.parent / "third_party" / "e420z" / "payloads" / name,
                     tools_dir.parent / "third_party" / name,
                     tools_dir / name):
            if cand.is_file():
                found = True
                break
        p.mods[name] = found
    if not all(p.mods.values()):
        p.notes.append("载荷不全：需要 third_party/e420z/payloads/n3mods.so + n3videoout.so")
    return p


def _fill_rndis_detail(p: Probe) -> None:
    """把 RNDIS 网卡的名字和当前 IPv4 记下来（只读注册表，不需要管理员）。

    "RNDIS 无" 这种提示没法排查；用户需要知道是"没网卡"还是"网卡在但地址是
    169.254.x（APIPA）"—— 后者只要配个静态 IP 就好。
    """
    try:
        from . import netcfg
    except Exception:                                          # noqa: BLE001
        return
    try:
        cands = netcfg.candidates()
    except Exception:                                          # noqa: BLE001
        return
    if not cands:
        p.rndis_name, p.rndis_ip = "", ""
        return
    best = cands[0]
    p.rndis_name = best.name or best.description
    p.rndis_ip = best.ipv4[0] if best.ipv4 else ""
    if not p.rndis_ip and p.rndis_name:
        # 注册表里没有（典型：DHCP 关闭 + APIPA），问 netsh 要真实地址
        try:
            p.rndis_ip = netcfg.current_ipv4(p.rndis_name)
        except Exception:                                      # noqa: BLE001
            pass


def refresh(p: Probe) -> Probe:
    """只刷新会变的那几项（USB 节点 / RNDIS / 4444 / 载荷），保留慢探测结果。

    ffmpeg 探测要起子进程（几百毫秒），不能每两秒跑一次；所以那个结果沿用
    上一次的。这个函数给 App 的后台线程用：插拔眼镜后界面能自动跟上。
    """
    if p.tools_dir is not None:
        nodes, err = _probe_usb(p.tools_dir)
        p.usb_nodes, p.usb_error = nodes, err
        for name in REQUIRED_MODS:
            found = False
            for cand in (p.tools_dir.parent / "third_party" / "e420z" / "payloads" / name,
                         p.tools_dir.parent / "third_party" / name,
                         p.tools_dir / name):
                if cand.is_file():
                    found = True
                    break
            p.mods[name] = found
    p.rndis_local, p.shell_open = _probe_net()
    _fill_rndis_detail(p)
    return p


def as_dict(p: Probe) -> dict:
    return {
        "tools_dir": str(p.tools_dir) if p.tools_dir else None,
        "missing_scripts": p.missing_scripts,
        "python": {"version": p.py_version, "64bit": p.py_64},
        "ffmpeg": p.ffmpeg,
        "ffprobe": p.ffprobe,
        "h264_cuvid": p.cuvid,
        "mods": p.mods,
        "usb_nodes": p.usb_nodes,
        "rndis_local_ip": p.rndis_local,
        "rndis_name": p.rndis_name,
        "rndis_ip": p.rndis_ip,
        "rndis_hint": p.rndis_hint,
        "shell_4444": p.shell_open,
        "stream_port": "not probed (would poison the single-client slot)",
        "notes": p.notes,
    }
