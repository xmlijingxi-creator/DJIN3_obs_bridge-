#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""导出本机的 USB 驱动状态（Markdown），用于两台机器对比 / 留证。

用法：
    python devtools\\usb_report.py                 # 打到屏幕
    python devtools\\usb_report.py -w docs\\x.md    # 写文件

只看不改：读注册表、读驱动文件签名、跑一次 libusb0 枚举。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _h(path: Path, algo: str = "sha256") -> str:
    try:
        h = hashlib.new(algo)
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest().upper()
    except OSError as exc:
        return f"<读取失败：{exc}>"


def _sig(path: Path) -> str:
    try:
        ps = ("$s=Get-AuthenticodeSignature -LiteralPath '%s';"
              "\"{0}|{1}\" -f $s.Status,$s.SignerCertificate.Subject" % path)
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                            "-Command", ps], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        out = (r.stdout or "").strip()
        if "|" in out:
            status, subject = out.split("|", 1)
            import re

            m = re.search(r"CN=([^,]+)", subject)
            return f"{status.strip()} / {m.group(1) if m else subject.strip()}"
        return out or "<未知>"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"<检查失败：{exc}>"


def _reg() -> dict:
    from n3tui import probe

    return probe.usb_driver_state()


def _instances() -> dict[str, str]:
    """接口 → 设备实例 ID（设备管理器里对号用）。"""
    out: dict[str, str] = {}
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Enum\USB") as root:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                up = name.upper()
                if not up.startswith("VID_2CA3&PID_0020"):
                    continue
                iface = "（父节点）"
                if "&MI_" in up:
                    iface = "MI_" + up.split("&MI_", 1)[1][:2]
                try:
                    with winreg.OpenKey(root, name) as dev:
                        inst = winreg.EnumKey(dev, 0)
                        with winreg.OpenKey(dev, inst) as ik:
                            try:
                                loc = str(winreg.QueryValueEx(
                                    ik, "LocationInformation")[0])
                            except OSError:
                                loc = ""
                    out[iface] = f"USB\\{up}\\{inst}" + (f"  (位置 {loc})" if loc else "")
                except OSError:
                    out[iface] = f"USB\\{up}"
    except Exception:                                          # noqa: BLE001
        pass
    return out


def _pnputil(oem: str) -> list[str]:
    """只截出 oem29.inf 那一条（pnputil 一次会列出上百个驱动包）。"""
    try:
        r = subprocess.run(["pnputil", "/enum-drivers"], capture_output=True,
                           text=True, encoding="mbcs", errors="replace", timeout=90)
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"<pnputil 不可用：{exc}>"]
    lines = [ln.rstrip() for ln in (r.stdout or "").splitlines()]
    start = None
    for i, ln in enumerate(lines):
        if "Published Name" in ln and oem.lower() in ln.lower():
            start = i
            break
    if start is None:
        return [f"<pnputil 里没有 {oem}>"]
    block: list[str] = []
    for ln in lines[start:]:
        if block and "Published Name" in ln:
            break
        block.append(ln.strip())
    return [ln for ln in block if ln][:14]


def build(fast: bool = False) -> str:
    """fast=True 跳过签名校验与 pnputil（这两步约 10 秒）。"""
    from n3tui import envcheck

    st = _reg()
    inst = _instances()
    lines: list[str] = []
    add = lines.append

    add("# 本机 USB 驱动状态（眼镜 2ca3:0020）")
    add("")
    add(f"- 采集时间：{__import__('time').strftime('%Y-%m-%d %H:%M:%S')}")
    add(f"- 主机：{platform.node()}　{platform.system()} {platform.release()}"
        f"（{platform.version()}）")
    add(f"- 采集脚本：`python devtools\\usb_report.py`")
    add("")

    add("## 1. 各接口绑定的驱动")
    add("")
    add("| 接口 | Service | 硬件 ID | 设备实例 |")
    add("|---|---|---|---|")
    hw = st.get("hwids") or {}
    for iface, svc in (st.get("interfaces") or {}).items():
        mark = svc if svc else "(无)"
        add(f"| {iface} | `{mark}` | `{hw.get(iface, '')}` | `{inst.get(iface, '')}` |")
    if not st.get("interfaces"):
        add("| - | 注册表里没有 VID_2CA3&PID_0020 | - | - |")
    add("")
    status, detail, fix = __import__("n3tui.probe", fromlist=["x"]).usb_driver_verdict(st)
    add(f"**结论**：`{status}` — {detail}")
    if fix:
        add(f"**下一步**：{fix}")
    add("")

    add("## 2. libusb0 枚举")
    add("")
    try:
        sys.path.insert(0, str(ROOT / "vendor" / "n3-b-mini" / "tools"))
        import dji_usb  # type: ignore

        nodes = dji_usb.list_devices()
        add(f"- `dji_usb.list_devices()` → **{len(nodes)}** 个节点"
            + ("（设备当前已连接）" if nodes else "（**当前没连上/没开 PC-OTG**）"))
        for n in nodes[:8]:
            add(f"  - `{n}`")
    except Exception as exc:                                   # noqa: BLE001
        add(f"- 枚举失败：{exc}")
    add("")

    add("## 3. 内核驱动文件")
    add("")
    driver = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "libusb0_device.sys"
    if driver.is_file():
        size = driver.stat().st_size
        add(f"- 路径：`{driver}`")
        add(f"- 大小：{size / 1024:.1f} KB")
        add(f"- 签名：{'<跳过>' if fast else _sig(driver)}")
        add(f"- SHA256：`{_h(driver)}`")
    else:
        add(f"- **不存在**：`{driver}`（这台机器还没装过该驱动）")
    add("")

    add("## 4. 驱动服务")
    add("")
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\libusb0_device") as k:
            vals = {}
            i = 0
            while True:
                try:
                    name, val, _t = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                vals[name] = val
            for n in ("ImagePath", "DisplayName", "Start", "Type"):
                if n in vals:
                    add(f"- `{n}` = `{vals[n]}`")
    except OSError as exc:
        add(f"- 读不到服务键：{exc}")
    add("")

    add("## 5. 驱动包（INF）")
    add("")
    inf, why = envcheck.find_driver_inf()
    add(f"- 检索结论：{why}")
    if inf:
        add(f"- 包：`{inf}`（SHA256 `{_h(inf)}`）")
        add("")
        add("```")
        for ln in (["<跳过（fast）>"] if fast else _pnputil(inf.name)):
            add(ln)
        add("```")
        add("")
        add("覆盖的硬件 ID（只列本机这 5 个接口）：")
        add("")
        try:
            raw = inf.read_bytes()
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff")
                              else "utf-8", errors="ignore")
            ids = [ln.strip() for ln in text.splitlines()
                   if "PID_0020&MI_0" in ln]
            add("```")
            for ln in ids[:8]:
                add(ln)
            if len(ids) > 8:
                add(f"… 还有 {len(ids) - 8} 行")
            add("```")
        except OSError as exc:
            add(f"- 读不到 INF：{exc}")
    add("")

    add("## 6. 随包分发的用户态 DLL")
    add("")
    dll = ROOT / "vendor" / "n3-b-mini" / "tools" / "libusb0.dll"
    if dll.is_file():
        add(f"- `{dll.relative_to(ROOT)}`：{dll.stat().st_size / 1024:.1f} KB，"
            f"SHA256 `{_h(dll)}`")
        add("- 只有用户态 DLL；**内核驱动与 INF 不在仓库里**（见 README）")
    add("")

    add("## 7. 怎么复测")
    add("")
    add("```powershell")
    add("python -m n3tui --diag                      # 看 USB 驱动绑定 一节")
    add("python -m n3tui --bind-driver --dry-run      # 看会执行什么，不动系统")
    add("python devtools\\usb_report.py -w docs\\usb-另一台.md   # 导出对比")
    add("```")
    add("")
    add("期望（绑好的机器）：`MI_03`~`MI_07` 全部是 `libusb0_device`，"
        "枚举到 **5** 个节点。")
    add("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="导出本机 USB 驱动状态")
    ap.add_argument("-w", "--write", metavar="文件", help="写到文件（UTF-8）")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")               # type: ignore[attr-defined]
    except Exception:                                          # noqa: BLE001
        pass
    text = build()
    if args.write:
        p = Path(args.write)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        print(f"已写入 {p}（{p.stat().st_size} 字节）")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
