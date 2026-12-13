# SPDX-License-Identifier: AGPL-3.0-or-later
"""环境准备：新机器上「能不能用」的 6 项检查 + 能自动修的自己修。

为什么单独一层：README 里那 5 条前置，靠用户记是记不住的。这里逐项检查并给出
**一条**可执行的下一步；其中 ffmpeg 可以直接下载/安装，驱动绑定只能指引（见下）。

检查项：
  1 python   64 位 + 版本
  2 mods     设备端两个 .so 载荷
  3 ffmpeg   中继需要（缺了可一键获取）
  4 usb      眼镜枚举 + MI_04 能否 claim（= libusb-win32 是否绑好）
  5 dji      DJI Assistant 2 是否在跑（会独占 MI_04）
  6 rndis    PC 侧 192.168.60.1/24

驱动为什么不能自动绑：给复合设备的某个 interface 换驱动，需要在设备管理器层面
改驱动绑定（Zadig 做的就是这件事），没有可脚本化的官方接口；`pnputil` 只能把
驱动包装进系统，不能把它绑到指定 interface。所以这里只做**精确诊断 + 指路**。
"""
from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"

ZADIG_URL = "https://zadig.akeo.ie/"
LIBUSB_URL = ("https://sourceforge.net/projects/libusb-win32/files/"
              "libusb-win32-releases/1.2.6.0/libusb-win32-bin-1.2.6.0.zip/download")
# 驱动只装一次：贴在环境准备屏上的四行说明
DRIVER_GUIDE = [
    "1) D 键打开下载页，下 libusb-win32-bin-1.2.6.0.zip（约 1 MB）",
    "2) 解压出的 inf-wizard.exe 放到 vendor\\libusb-win32\\",
    "3) 按 I 启动它 → 选 0x2CA3 / 0x0020 / Interface 3~7 → Install",
    "4) 按 R 复查，5 项全绿即可；绑过一次，以后按 B 就能自动重绑",
]
FFMPEG_RELEASES = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest"
FFMPEG_ASSET_HINT = "win64-gpl.zip"


@dataclass
class Check:
    id: str
    title: str
    status: str
    detail: str = ""
    fix: str = ""           # 一句话的"下一步"


def _py() -> Check:
    ver = sys.version.split()[0]
    if sys.maxsize <= 2 ** 32:
        return Check("python", "Python 64 位", FAIL, f"当前 {ver} 是 32 位",
                     "装 64 位 Python 3.10+：python.org/downloads")
    parts = tuple(int(x) for x in ver.split(".")[:2])
    if parts < (3, 9):
        return Check("python", "Python 64 位", FAIL, f"当前 {ver} 太旧",
                     "装 Python 3.10+（64 位）")
    return Check("python", "Python 64 位", OK, f"{ver} 64-bit")


def _mods(tools_dir: Path | None, probe) -> Check:
    if tools_dir is None:
        return Check("mods", "设备端载荷", FAIL, "找不到 n3-b-mini/tools",
                     "把 n3-b-mini 放到 vendor/ 下，或用 N3_TOOLS 指定")
    missing = [n for n, ok in (probe.mods or {}).items() if not ok]
    if missing:
        return Check("mods", "设备端载荷", FAIL, "缺 " + ", ".join(missing),
                     "补齐 third_party/e420z/payloads/，或用 N3_MOD_DIR 指定")
    return Check("mods", "设备端载荷", OK, "n3mods.so + n3videoout.so 就位")


def _short(path: str, width: int = 52) -> str:
    return path if len(path) <= width else "…" + path[-(width - 1):]


def _ffmpeg(tools_dir: Path | None, probe) -> Check:
    ff = getattr(probe, "ffmpeg", None)
    if not ff:
        # probe 可能是 deep=False 的快照，这里再按 n3env + 注册表 PATH 找一次
        ff = _existing_ffmpeg(tools_dir)
    if ff:
        return Check("ffmpeg", "ffmpeg", OK, _short(str(ff)))
    from . import winpath

    extra = len(winpath.extra_dirs())
    why = f"没找到（查了 {len(winpath.merged_dirs())} 个 PATH 目录"
    if extra:
        why += f"，其中 {extra} 个是注册表里有、当前进程看不到的"
    why += "）"
    return Check("ffmpeg", "ffmpeg", WARN, why,
                 "按 F 自动获取（下载便携版到 vendor/，不改系统）；"
                 "或确认 ffmpeg.exe 在 PATH 里后重开终端")


def _usb(tools_dir: Path | None, probe) -> Check:
    if tools_dir is None:
        return Check("usb", "USB / 驱动", SKIP, "没有 tools，跳过", "")
    nodes = getattr(probe, "usb_nodes", 0)
    from . import probe as probe_mod

    state = probe_mod.usb_driver_state()
    wrong = state.get("wrong") or {}

    # ① 注册表说某个接口绑的是别的驱动 —— 这就是"无驱动"，跟插没插线无关
    if wrong:
        first = next(iter(wrong.items()))
        return Check("usb", "USB / 驱动", FAIL,
                     f"{first[0]} 绑的是 {first[1]}，不是 libusb0_device",
                     "用 Zadig 给 MI_03~MI_07 绑 libusb-win32（按 Z 打开下载页）")

    # ② 一个节点都枚举不到 —— 线/模式问题（注册表里的旧记录不算数）
    if not nodes:
        extra = ""
        good = state.get("libusb_ifaces") or []
        if good:
            extra = f"；注册表里有旧记录（{len(good)} 个已绑），但当前枚举不到"
        return Check("usb", "USB / 驱动", WARN, f"libusb0 枚举不到设备（0 个节点）{extra}",
                     "插线 + 眼镜里开『设置→关于→OTG 有线连接』；再拔插一次 USB")

    # ③ 绑好了，再看 MI_04 能不能真的 claim
    try:
        sys.path.insert(0, str(tools_dir))
        import dji_usb  # type: ignore
        rows = dji_usb.probe_claims((3, 4, 5, 6, 7))
    except Exception as exc:                                   # noqa: BLE001
        return Check("usb", "USB / 驱动", WARN,
                     f"枚举到 {nodes} 个节点，但 claim 检查失败：{exc}",
                     "跑 `python doctor.py` 看细节")
    mi4_ok = any((r.get("claims") or {}).get(4) == 0 for r in rows)
    if mi4_ok:
        return Check("usb", "USB / 驱动", OK, f"{len(rows)} 个节点，MI_04 可 claim")
    return Check("usb", "USB / 驱动", FAIL, f"{len(rows)} 个节点，但 MI_04 不能 claim",
                 "关掉 DJI Assistant 2（它独占 MI_04）；仍不行拔插 USB 后按 R")


def _dji_assistant() -> Check:
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"],
                             capture_output=True, text=True, encoding="mbcs",
                             errors="replace", timeout=15).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return Check("dji", "DJI Assistant 2", SKIP, "查不到进程列表", "")
    hits = [ln.split(",")[0].strip('"') for ln in out.splitlines()
            if "dji" in ln.lower()]
    if hits:
        return Check("dji", "DJI Assistant 2", WARN, f"正在运行：{hits[0]}",
                     "关掉它（它会独占 MI_04）")
    return Check("dji", "DJI Assistant 2", OK, "没在运行")


def _rndis(netcfg) -> Check:
    try:
        if netcfg.link_ready():
            return Check("rndis", "RNDIS 网卡", OK,
                         f"192.168.60.1 已配（源地址 {netcfg.route_source()}）")
        cands = netcfg.candidates()
        ip = ""
        if cands:
            ip = netcfg.current_ipv4(cands[0].name) or ""
        if ip:
            return Check("rndis", "RNDIS 网卡", WARN, f"{cands[0].name} = {ip}",
                         "按『配置网卡 IP』配 192.168.60.1/24")
        if cands:
            return Check("rndis", "RNDIS 网卡", WARN, f"{cands[0].name} 无 IP",
                         "按『配置网卡 IP』配 192.168.60.1/24")
        return Check("rndis", "RNDIS 网卡", WARN, "没找到 Remote NDIS 网卡",
                     "插线；若仍没有就拔插 USB 让 Windows 重新枚举")
    except Exception as exc:                                   # noqa: BLE001
        return Check("rndis", "RNDIS 网卡", WARN, f"检查失败：{exc}", "")


def run(tools_dir: Path | None, probe) -> list[Check]:
    from . import netcfg

    return [_py(), _mods(tools_dir, probe), _ffmpeg(tools_dir, probe),
            _usb(tools_dir, probe), _dji_assistant(), _rndis(netcfg)]


def diagnose_ffmpeg(tools_dir: Path | None, limit: int = 40) -> list[str]:
    """把 ffmpeg 的查找过程逐条打出来——"为什么说找不到"看这个，不靠猜。"""
    from . import probe, winpath

    out: list[str] = []
    out.append(f"N3_FFMPEG       = {os.environ.get('N3_FFMPEG') or '(未设置)'}")
    from shutil import which

    out.append(f"which('ffmpeg') = {which('ffmpeg') or '(进程 PATH 里没有)'}")
    extra = winpath.extra_dirs()
    out.append(f"注册表 PATH     = {len(winpath.registry_path_dirs())} 个目录"
               f"（其中 {len(extra)} 个进程 PATH 里没有）")
    ff_dir_hits = [d for d in winpath.merged_dirs() if "ffmpeg" in d.lower()]
    out.append(f"PATH 中含 'ffmpeg' 的目录 = {ff_dir_hits or '(没有)'}")

    # 逐个候选给出结论
    cands: list[str] = []
    if tools_dir is not None:
        try:
            if str(tools_dir) not in sys.path:
                sys.path.insert(0, str(tools_dir))
            import n3env  # type: ignore

            probe.reset_exe_cache(tools_dir)
            for d in n3env._portable_dirs():          # noqa: SLF001
                cands += [os.path.join(d, n) for n in ("ffmpeg.exe", "ffmpeg")]
            img = n3env._imageio_ffmpeg("ffmpeg")     # noqa: SLF001
            if img:
                cands.append(img)
            for d in n3env._common_dirs():            # noqa: SLF001
                cands += [os.path.join(d, n) for n in ("ffmpeg.exe", "ffmpeg")]
            cands += n3env._winget_packages("ffmpeg.exe")   # noqa: SLF001
        except Exception as exc:                       # noqa: BLE001
            out.append(f"(读 n3env 候选失败：{exc})")
    cands += [os.path.join(d, "ffmpeg.exe") for d in winpath.merged_dirs()]

    seen: set[str] = set()
    shown = 0
    found: str | None = None
    for c in cands:
        key = c.lower()
        if key in seen:
            continue
        seen.add(key)
        exists = os.path.isfile(c)
        if not exists:
            continue
        ok, why = probe.validate_exe(c)
        out.append(f"  {'OK  ' if ok else 'FAIL'} {c}" + ("" if ok else f"  ({why})"))
        shown += 1
        if ok and found is None:
            found = c
        if shown >= limit:
            out.append("  …（省略更多候选）")
            break
    if shown == 0:
        out.append("  没有任何候选文件存在（连 imageio-ffmpeg / 常见安装目录都没有）")
    out.append(f"结论：{'找到 ' + found if found else '没找到可用的 ffmpeg'}")
    return out


# ---------------------------------------------------------------------------
# 驱动绑定：能自动到什么程度
# ---------------------------------------------------------------------------
#
# 事实（本机实测）：
#   * 绑好的接口在注册表里是 Service=libusb0_device，驱动文件
#     C:\Windows\System32\drivers\libusb0_device.sys 带微软 WHQL 签名；
#   * 这套绑定来自一个 INF（本机是 C:\Windows\INF\oem29.inf），它同时声明了
#     USB\VID_2CA3&PID_0020&MI_03 .. MI_07 → libusb0_device。
#
# 所以：
#   * 机器上**已经装过**这个驱动包 → 可以用 pnputil 把它重新应用到这 5 个接口
#     （需要管理员/UAC，程序能代跑）；
#   * 全新机器**没有**这个包 → 必须先把驱动包弄进来（Zadig 一次，或自己提供
#     libusb0_device.sys + INF）。这一步涉及安装内核驱动，不做静默自动化。

VENDOR_KEY = "VID_2CA3&PID_0020"
NEED_IFACES = ("MI_03", "MI_04", "MI_05", "MI_06", "MI_07")


LIBUSB_CLASS_GUID = "{eb781aaf-9c70-4523-a5df-642a87eca567}"   # libusb-win32 devices


def _inf_from_class_key() -> tuple[Path | None, str]:
    """走类键（毫秒级）：每个已绑设备都记着 InfPath + MatchingDeviceId。"""
    try:
        import winreg
    except ImportError:
        return None, "没有 winreg"
    key = (r"SYSTEM\CurrentControlSet\Control\Class" + "\\" + LIBUSB_CLASS_GUID)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as cls:
            names: list[str] = []
            i = 0
            while True:
                try:
                    names.append(winreg.EnumKey(cls, i))
                except OSError:
                    break
                i += 1
            for sub in names:
                try:
                    with winreg.OpenKey(cls, sub) as k:
                        try:
                            inf = str(winreg.QueryValueEx(k, "InfPath")[0])
                        except OSError:
                            continue
                        try:
                            mid = str(winreg.QueryValueEx(k, "MatchingDeviceId")[0])
                        except OSError:
                            mid = ""
                    if VENDOR_KEY.lower() in mid.lower() and inf:
                        p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "INF" / inf
                        if p.is_file():
                            return p, f"从类键读到 {inf}（{mid}）"
                except OSError:
                    continue
    except OSError:
        return None, "没有 libusb-win32 设备类键"
    return None, "类键下没有 2ca3:0020 的设备"


def _inf_from_files() -> tuple[Path | None, str]:
    """兜底：扫 %SystemRoot%\\INF\\oem*.inf（慢，结果缓存）。"""
    inf_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "INF"
    if not inf_dir.is_dir():
        return None, f"没有 {inf_dir}"
    hits: list[Path] = []
    try:
        files = sorted(inf_dir.glob("oem*.inf"))
    except OSError as exc:
        return None, f"读不到 {inf_dir}：{exc}"
    for f in files:
        try:
            raw = f.read_bytes()
        except OSError:
            continue
        # INF 多半是 UTF-16LE（带 BOM），按 utf-8 读会变成 V\0I\0D\0 而匹配不到
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = raw.decode("utf-16", errors="ignore")
        else:
            text = raw.decode("utf-8", errors="ignore")
        up = text.upper()
        if VENDOR_KEY in up and "LIBUSB" in up:
            hits.append(f)
    if hits:
        return hits[0], f"扫 INF 目录找到 {len(hits)} 个候选：" + ", ".join(
            h.name for h in hits[:4])
    return None, "这台机器还没装过该驱动包（没有匹配的 oem*.inf）"


def find_driver_inf() -> tuple[Path | None, str]:
    """找覆盖 2ca3:0020 的 libusb-win32 驱动包。返回 (路径, 说明)。

    先查类键（毫秒级、还带 MatchingDeviceId），没有再扫 INF 目录。
    """
    if os.name != "nt":
        return None, "非 Windows"
    p, why = _inf_from_class_key()
    if p is not None:
        return p, why
    return _inf_from_files()


def bind_plan(inf: Path | None) -> list[list[str]]:
    """要执行的命令序列（不含提权）。inf 为空时返回空列表。"""
    if inf is None:
        return []
    return [
        ["pnputil", "/add-driver", str(inf), "/install"],
        ["pnputil", "/scan-devices"],
    ]


def bind_driver(dry_run: bool = False) -> int:
    """把已安装的驱动包重新应用到眼镜的 5 个接口上。返回进程退出码。"""
    st = None
    try:
        from . import probe

        st = probe.usb_driver_state()
    except Exception:                                          # noqa: BLE001
        st = {}
    wrong = (st or {}).get("wrong") or {}
    if not wrong:
        _log("[driver] 注册表里 5 个接口已经都是 libusb0_device，无需重绑")
        return 0

    inf, why = find_driver_inf()
    _log(f"[driver] {why}")
    if inf is None:
        _log("[driver] 无法自动绑定：这台机器没有可复用的驱动包。")
        _log("[driver] 请用 Zadig 装一次（Options → List All Devices → 选 MI_0x →")
        _log("[driver] libusb-win32 → Install/Replace Driver），之后本机就能自动重绑。")
        return 3
    plan = bind_plan(inf)
    if dry_run:
        _log("[driver] --dry-run：将执行")
        for cmd in plan:
            _log("    " + " ".join(cmd))
        _log("[driver] （真跑需要管理员：UAC）")
        return 0

    from . import netcfg

    if not netcfg.is_admin():
        _log("[driver] 需要管理员权限，正在弹 UAC …")
        ok, msg = netcfg.run_elevated(["-m", "n3tui", "--bind-driver"])
        if not ok:
            _log(f"[driver] 提权失败：{msg}")
            return 4
        _log("[driver] 提权进程已完成，按 R 重新检查")
        return 0

    for cmd in plan:
        _log("[driver] " + " ".join(cmd))
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="mbcs", errors="replace", timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            _log(f"[driver] 执行失败：{exc}")
            return 5
        for line in (r.stdout or "").strip().splitlines()[-6:]:
            _log("  " + line.strip())
        if r.returncode != 0:
            _log(f"[driver] 退出码 {r.returncode}")
            return 6
    _log("[driver] 完成。若设备还没绑上：拔插一次 USB，再看 --diag")
    return 0


def find_driver_tool() -> tuple[Path | None, str]:
    """找 inf-wizard.exe / zadig.exe（用户自己下载解压的，仓库不携带）。

    搜索顺序：exe 同目录 → 仓库 vendor\\libusb-win32\\ → %LOCALAPPDATA%\\libusb-win32\\ → 下载目录。
    """
    names = ("inf-wizard.exe", "zadig.exe", "zadig-*.exe")
    roots: list[Path] = []
    try:
        import sys as _sys

        if getattr(_sys, "frozen", False):
            roots.append(Path(_sys.executable).resolve().parent)
        meipass = getattr(_sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    except Exception:                                          # noqa: BLE001
        pass
    here = Path(__file__).resolve().parent.parent
    roots += [here, here / "vendor" / "libusb-win32", here / "vendor"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "libusb-win32")
    prof = os.environ.get("USERPROFILE")
    if prof:
        roots.append(Path(prof) / "Downloads")

    seen: set[str] = set()
    for root in roots:
        if not root or str(root) in seen:
            continue
        seen.add(str(root))
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        for pat in names:
            try:
                for hit in sorted(root.glob(pat)):
                    if hit.is_file():
                        return hit, f"找到 {hit.name}：{hit}"
            except OSError:
                continue
    return None, ("没找到 inf-wizard.exe / zadig.exe。下载 libusb-win32 的二进制包，"
                  "把 inf-wizard.exe 放到 vendor\\libusb-win32\\ 或 exe 同目录即可")


def summary(checks: list[Check]) -> tuple[int, int, int]:
    ok = sum(1 for c in checks if c.status == OK)
    warn = sum(1 for c in checks if c.status == WARN)
    bad = sum(1 for c in checks if c.status == FAIL)
    return ok, warn, bad


# ---------------------------------------------------------------------------
# ffmpeg 自动获取：winget 优先，不行就下便携版（免安装、免管理员）
# ---------------------------------------------------------------------------


def _log(msg: str) -> None:
    print(msg, flush=True)


def _have_ffmpeg(path: str) -> bool:
    try:
        r = subprocess.run([path, "-version"], capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _which_ffmpeg() -> str | None:
    from shutil import which

    w = which("ffmpeg")
    return w if w and _have_ffmpeg(w) else None


def _existing_ffmpeg(tools_dir: Path | None) -> str | None:
    """统一走 probe.resolve_ffmpeg —— 与离线自检、状态条完全同一条路径。"""
    from . import probe

    hit, _source = probe.resolve_ffmpeg(tools_dir)
    return hit


def _winget(timeout: int = 120) -> bool:
    """显式 opt-in 才用：winget 会改系统，而且不少机器上它是坏的。"""
    from shutil import which

    if not which("winget"):
        _log("[ffmpeg] 没有 winget")
        return False
    _log("[ffmpeg] 尝试 winget install Gyan.FFmpeg（最多等 %ds）…" % timeout)
    cmd = ["winget", "install", "--id", "Gyan.FFmpeg", "-e",
           "--accept-package-agreements", "--accept-source-agreements",
           "--disable-interactivity"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        _log("[ffmpeg] winget 超时（这台机器的 winget 源可能是坏的）")
        return False
    except (OSError, subprocess.SubprocessError) as exc:
        _log(f"[ffmpeg] winget 调用失败：{exc}")
        return False
    for line in ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-4:]:
        _log("  " + line.strip())
    if _which_ffmpeg():
        return True
    _log(f"[ffmpeg] winget rc={r.returncode}，装没装上看不到（可能要重开终端）")
    return False


def _resolve_asset(timeout: float = 30) -> tuple[str, int] | None:
    """从 GitHub API 找 win64-gpl.zip 资产，返回 (url, size)。"""
    req = urllib.request.Request(FFMPEG_RELEASES, headers={
        "User-Agent": "n3-suite", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        import json

        data = json.load(r)
    for asset in data.get("assets", []):
        name = asset.get("name", "")
        if name.endswith(FFMPEG_ASSET_HINT):
            return asset["browser_download_url"], int(asset.get("size") or 0)
    return None


def _download(url: str, dst: Path, size: int = 0) -> bool:
    _log(f"[ffmpeg] 下载 {url}")
    if size:
        _log(f"[ffmpeg] 大小约 {size / 1048576:.0f} MB")
    tmp = dst.with_suffix(".part")
    done = 0
    last = -1
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "n3-suite"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as fh:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                pct = int(done * 100 / size) if size else 0
                if pct != last and pct % 10 == 0:
                    _log(f"[ffmpeg] {done / 1048576:.0f} MB / {pct}%")
                    last = pct
        tmp.replace(dst)
        return True
    except Exception as exc:                                   # noqa: BLE001
        _log(f"[ffmpeg] 下载失败：{exc}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def _extract(zip_path: Path, dest: Path) -> list[str]:
    """把 zip 里的 bin/ff*.exe 解到 dest，返回放好的文件名。"""
    dest.mkdir(parents=True, exist_ok=True)
    got: list[str] = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = Path(info.filename).name
            if not name.lower().startswith(("ffmpeg", "ffprobe", "ffplay")):
                continue
            if not name.lower().endswith(".exe"):
                continue
            with zf.open(info) as src, open(dest / name, "wb") as out:
                out.write(src.read())
            got.append(name)
    return got


def fetch_ffmpeg(mini_root: Path, tools_dir: Path | None = None,
                 dry_run: bool = False, use_winget: bool = False) -> int:
    """把 ffmpeg 弄到能用的地方。返回 0 成功 / 非 0 失败。

    默认走**便携版**：下载到 vendor/n3-b-mini/third_party/ffmpeg/bin，
    n3env 会自动探测到。不改系统、不需要管理员、卸载就删目录。
    winget 只在显式 `--winget` 时使用（它会改系统，而且实测不少机器上源是坏的）。
    """
    found = _existing_ffmpeg(tools_dir)
    if found:
        _log(f"[ffmpeg] 已经可用：{found}")
        _log("[ffmpeg] 不需要再装")
        return 0

    if use_winget and not dry_run:
        if _winget():
            _log("[ffmpeg] winget 安装成功")
            return 0
        _log("[ffmpeg] winget 不行，回落到便携版")

    if dry_run:
        _log("[ffmpeg] --dry-run：只解析下载地址，不下载")
        try:
            asset = _resolve_asset()
        except Exception as exc:                               # noqa: BLE001
            _log(f"[ffmpeg] 解析失败：{exc}")
            return 2
        if not asset:
            _log("[ffmpeg] 没找到 win64-gpl.zip 资产")
            return 2
        _log(f"[ffmpeg] 会下载：{asset[0]}（{asset[1] / 1048576:.0f} MB）")
        _log(f"[ffmpeg] 会解到：{mini_root / 'third_party' / 'ffmpeg' / 'bin'}")
        return 0

    try:
        asset = _resolve_asset()
    except Exception as exc:                                   # noqa: BLE001
        _log(f"[ffmpeg] 取下载地址失败：{exc}")
        return 2
    if not asset:
        _log("[ffmpeg] 没找到可用的便携版资产")
        return 2
    url, size = asset

    target_dir = mini_root / "third_party" / "ffmpeg" / "bin"
    tmp_zip = mini_root / "third_party" / "ffmpeg" / "_ffmpeg.zip"
    tmp_zip.parent.mkdir(parents=True, exist_ok=True)
    if not _download(url, tmp_zip, size):
        return 3
    try:
        got = _extract(tmp_zip, target_dir)
    finally:
        try:
            tmp_zip.unlink()
        except OSError:
            pass
    _log(f"[ffmpeg] 解出：{', '.join(got) or '(空)'}")
    if not got:
        return 4
    exe = target_dir / "ffmpeg.exe"
    _log(f"[ffmpeg] 验证 {exe} -version …")
    if not _have_ffmpeg(str(exe)):
        _log("[ffmpeg] 解出来的 ffmpeg.exe 跑不起来")
        return 5
    _log(f"[ffmpeg] 完成：{exe}")
    _log("[ffmpeg] 新空间不用改 PATH：n3env 会自动找到这个目录")
    return 0


def main_fetch(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    dry = "--dry-run" in argv
    use_winget = "--winget" in argv
    root = Path(__file__).resolve().parent.parent / "vendor" / "n3-b-mini"
    _log(f"[ffmpeg] 目标目录：{root}")
    return fetch_ffmpeg(root, root / "tools", dry_run=dry, use_winget=use_winget)
