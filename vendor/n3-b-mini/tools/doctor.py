"""doctor.py — DJI Goggles N3 USB 链路一站式体检（取代 test_mi4.py / test_mi4b.py）。

用途
    按 ``[ OK ] / [WARN] / [FAIL]`` 逐项检查：Python 位宽/版本、libusb0.dll
    是否存在并能加载、结构体偏移自检（verify_layout）、逐节点 claim 矩阵
    （接口 3..7）与 MI_04 识别、可选的只读通路自检（**只读，不发送任何数据**）、
    以及本机依赖（ffmpeg/ffprobe/两个 mod 载荷）与网卡配置备份目录。
    结束时打印 ``SUMMARY: n OK / n WARN / n FAIL``，有 FAIL 则退出码 1。

文档
    ``09-核实与修改计划.md`` B-5（合并 test_mi4 + test_mi4b）；
    ``01-设备与连接.md``；``03-root-通道.md`` §3；``07-风险与恢复.md``。

依赖
    ``dji_usb.py`` + 同目录 ``libusb0.dll``。仅标准库
    （argparse / hashlib / json / os / sys / time）。

注意
    * **不做 PnP/WMI 查询**（沙箱/权限可能禁止）：型号检查改为基于
      libusb0 枚举到的 VID:PID，是"可选检查"，不满足只记 WARN。
    * 读写自检不发 DUML 帧：只做 200 ms 的 bulk IN，验证"空闲时应正常超时"。

用法
    python doctor.py
    python doctor.py --no-rw
    python doctor.py --json
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import n3env  # noqa: E402  （同目录共享模块：仓库路径 / ffmpeg 探测 / mod 载荷）

DLL_PATH = os.path.join(HERE, "libusb0.dll")
# 网卡配置备份目录：默认放仓库 logs/ 下（不写死 C:\ProgramData），可用 N3_BACKUP_DIR 覆盖
BACKUP_DIR = os.environ.get("N3_BACKUP_DIR") or os.path.join(n3env.ROOT, "logs", "net_backup")
IFACES = (3, 4, 5, 6, 7)
RW_READS = 3
RW_TIMEOUT_MS = 200


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, level: str, name: str, detail: str) -> None:
        self.checks.append({"level": level, "name": name, "detail": detail})

    def ok(self, name: str, detail: str = "") -> None:
        self.add("OK", name, detail)

    def warn(self, name: str, detail: str = "") -> None:
        self.add("WARN", name, detail)

    def fail(self, name: str, detail: str = "") -> None:
        self.add("FAIL", name, detail)

    def counts(self) -> dict:
        return {
            "ok": sum(1 for c in self.checks if c["level"] == "OK"),
            "warn": sum(1 for c in self.checks if c["level"] == "WARN"),
            "fail": sum(1 for c in self.checks if c["level"] == "FAIL"),
        }

    def render(self) -> str:
        lines = []
        for c in self.checks:
            tag = {"OK": "[ OK ]", "WARN": "[WARN]", "FAIL": "[FAIL]"}[c["level"]]
            lines.append("%s %s: %s" % (tag, c["name"], c["detail"]))
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# 各项检查
# ---------------------------------------------------------------------------


def _check_toolchain(report: Report, extra: dict) -> None:
    """与设备无关的本机依赖：ffmpeg/ffprobe、两个 mod 载荷。

    这些是"换一台机器最容易缺的东西"，所以放进体检并逐个给出修复建议；
    缺 ffmpeg 只影响 PC 侧消费（relay/vcam/录制），不影响 USB/root 链路，故记 WARN。
    """
    tc: dict = {}
    ff = n3env.find_ffmpeg()
    tc["ffmpeg"] = ff
    if ff:
        report.ok("ffmpeg", ff)
        cuvid = n3env.has_decoder(ff, "h264_cuvid")
        tc["h264_cuvid"] = cuvid
        report.ok("h264_cuvid",
                  "可用（vcam 默认启用硬解）" if cuvid else "不可用（自动回落软件解码，功能不受影响）")
    else:
        report.warn("ffmpeg",
                    "未找到：relay/vcam/录制不可用。设 N3_FFMPEG=<路径>，或 winget install Gyan.FFmpeg")

    pr = n3env.find_ffprobe(ffmpeg_path=ff or "")
    tc["ffprobe"] = pr
    if pr:
        report.ok("ffprobe", pr)
    else:
        report.warn("ffprobe", "未找到：n3_bw.py --stream / latency_probe 的精度会下降。设 N3_FFPROBE=<路径>")

    mods: dict[str, str | None] = {}
    for name in ("n3mods.so", "n3encstream.so"):
        p = n3env.find_mod(name)
        mods[name] = p
        if p:
            report.ok("mod %s" % name, p)
        else:
            report.warn("mod %s" % name,
                        "缺失：n3_start.py 无法部署。放到 third_party/e420z/payloads/，"
                        "或用 N3_MOD_DIR 指向所在目录")
    tc["mods"] = mods

    # 路径 B（虚拟摄像头）的 Python 依赖：只影响 vcam，不影响 USB/root/relay
    pkgs: dict[str, bool] = {}
    for mod in ("numpy", "pyvirtualcam"):
        try:
            pkgs[mod] = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            pkgs[mod] = False
    tc["packages"] = pkgs
    missing_pkgs = [m for m, ok in pkgs.items() if not ok]
    if missing_pkgs:
        report.warn("vcam deps", "缺少 %s：路径 B（虚拟摄像头）不可用；pip install pyvirtualcam numpy"
                    % ", ".join(missing_pkgs))
    else:
        report.ok("vcam deps", "numpy + pyvirtualcam 可用")

    extra["toolchain"] = tc


def _check_python(report: Report, extra: dict) -> bool:
    bits = 64 if sys.maxsize > 2 ** 32 else 32
    ver = sys.version.split()[0]
    extra["python"] = {"version": ver, "bits": bits, "executable": sys.executable}
    if bits == 64:
        report.ok("python", "%s 64-bit (%s)" % (ver, sys.executable))
        return True
    report.fail(
        "python",
        "%s 是 32 位解释器：指针宽度与 libusb0.dll(x64) 及实测结构体偏移不匹配，"
        "请换 64 位 Python" % ver,
    )
    return False


def _check_dll(report: Report, extra: dict) -> str | None:
    """返回 sha256；文件缺失返回 None。"""
    extra["dll"] = {"path": DLL_PATH, "exists": os.path.isfile(DLL_PATH),
                    "size": None, "sha256": None, "loaded": False}
    if not os.path.isfile(DLL_PATH):
        report.fail("libusb0.dll", "缺失: %s" % DLL_PATH)
        return None
    try:
        with open(DLL_PATH, "rb") as fh:
            blob = fh.read()
        sha = hashlib.sha256(blob).hexdigest()
    except OSError as exc:
        report.fail("libusb0.dll", "无法读取 %s: %s" % (DLL_PATH, exc))
        return None
    extra["dll"].update(size=len(blob), sha256=sha)
    report.ok("libusb0.dll", "%d B sha256=%s" % (len(blob), sha))
    return sha


def _check_backup(report: Report, extra: dict) -> None:
    exists = os.path.isdir(BACKUP_DIR)
    extra["backup_dir"] = {"path": BACKUP_DIR, "exists": exists}
    if exists:
        report.ok("gadget backup", "网卡配置备份路径存在: %s" % BACKUP_DIR)


def _run_checks(report: Report, extra: dict, no_rw: bool) -> None:
    # 0) 本机依赖（ffmpeg/ffprobe/mod 载荷）：与设备是否连接无关，永远检查
    _check_toolchain(report, extra)

    # 1) Python 位宽/版本
    if not _check_python(report, extra):
        _check_backup(report, extra)
        return

    # 2) libusb0.dll 存在 + sha256
    if _check_dll(report, extra) is None:
        _check_backup(report, extra)
        return

    # 2b) 能否加载（import dji_usb 会尝试 WinDLL；32 位时这里会抛 UsbError）
    try:
        import dji_usb
    except Exception as exc:  # noqa: BLE001 - 体检必须给出可读结论而非 traceback
        report.fail("dji_usb import", "%s: %s" % (type(exc).__name__, exc))
        _check_backup(report, extra)
        return
    extra["dll"]["loaded"] = dji_usb.lib is not None
    if dji_usb.lib is None:
        report.fail("libusb0 load", "WinDLL 加载失败: %s" % (dji_usb.DLL_LOAD_ERROR,))
        _check_backup(report, extra)
        return
    report.ok("libusb0 load", "WinDLL 加载成功")

    # 3) 枚举节点 + 结构体布局自检
    try:
        nodes = dji_usb.list_devices()
    except dji_usb.UsbLayoutError as exc:
        report.fail("enumerate", "枚举失败（偏移不符）: %s" % exc)
        _check_backup(report, extra)
        return
    except dji_usb.UsbError as exc:
        report.fail("enumerate", "枚举失败: %s" % exc)
        _check_backup(report, extra)
        return

    extra["nodes"] = [
        {"vid": "0x%04x" % vid, "pid": "0x%04x" % pid,
         "filename": name, "ptr": ptr}
        for vid, pid, name, ptr in nodes
    ]
    candidates = [
        n for n in nodes
        if n[0] == dji_usb.VID_DJI and n[1] == dji_usb.PID_GOGGLES_N3
    ]
    extra["device_present"] = bool(candidates)

    if candidates:
        try:
            dji_usb.verify_layout()
            report.ok("verify_layout", "偏移自检通过（%d 个节点）" % len(nodes))
        except dji_usb.UsbLayoutError as exc:
            report.fail("verify_layout", str(exc))
    elif nodes:
        report.warn(
            "verify_layout",
            "跳过：枚举到 %d 个 libusb0 节点但没有 2ca3:0020（设备未连接？）"
            % len(nodes),
        )
    else:
        report.warn(
            "verify_layout",
            "跳过：未枚举到任何 libusb0 节点（设备未连接？无法验证偏移）",
        )

    # 3b) 可选：型号/VID:PID 检查（不查 PnP/WMI，失败即 WARN）
    if nodes:
        if candidates:
            report.ok("VID:PID", "2ca3:0020 × %d 节点" % len(candidates))
        else:
            report.warn(
                "VID:PID",
                "未发现 2ca3:0020（可选检查；不做 PnP/WMI 查询）",
            )

    # 4) 逐节点 claim 矩阵（接口 3..7）+ MI_04 识别
    mi4_row = None
    if not candidates:
        report.warn("claim matrix", "跳过：无 2ca3:0020 节点")
    else:
        rows: list[dict] = []
        try:
            rows = dji_usb.probe_claims(IFACES)
        except Exception as exc:  # noqa: BLE001 - 体检路径：报告而非崩
            report.fail("claim matrix", "%s: %s" % (type(exc).__name__, exc))
        extra["claims"] = rows
        for idx, row in enumerate(rows, 1):
            rcs = " ".join(
                "MI%d=%s" % (itf, row["claims"].get(itf, "?")) for itf in IFACES
            )
            if row["open_rc"] == 0:
                report.ok("claim node %d" % idx, "%s | %s" % (row["filename"], rcs))
            else:
                report.fail(
                    "claim node %d" % idx,
                    "%s | usb_open 失败: %s"
                    % (row["filename"], row["errors"].get("open", "?")),
                )
        if not rows:
            report.warn("claim matrix", "没有可检查的 2ca3:0020 节点")
        else:
            mi4_rows = [r for r in rows if r["claims"].get(4) == 0]
            if mi4_rows:
                mi4_row = mi4_rows[0]
                report.ok("MI_04 node", mi4_row["filename"])
            else:
                report.fail(
                    "MI_04 claim",
                    "所有节点 claim 接口 4 均失败（DJI Assistant 2 占用 MI4？"
                    "关闭它后重试）",
                )

    # 5) 可选只读通路自检（不发任何数据）
    if no_rw:
        report.warn("rw self-test", "跳过（--no-rw）")
    elif mi4_row is None:
        report.warn("rw self-test", "跳过：没有可用的 MI_04 节点")
    else:
        timeouts = 0
        got = 0
        try:
            with dji_usb.Mi4(iface=4) as m:
                for _ in range(RW_READS):
                    try:
                        data = m.read(512, RW_TIMEOUT_MS)
                    except dji_usb.UsbTimeout:
                        timeouts += 1
                    else:
                        got += len(data)
        except dji_usb.UsbError as exc:
            report.fail("rw self-test", "bulk IN 通路失败: %s" % exc)
        else:
            if timeouts == RW_READS:
                report.ok(
                    "rw self-test",
                    "读通路正常：%d/%d 次 %d ms 读均正常超时（空闲预期，未发送数据）"
                    % (timeouts, RW_READS, RW_TIMEOUT_MS),
                )
            elif got > 0:
                report.ok(
                    "rw self-test",
                    "读通路正常：收到 %d B（未发送数据）" % got,
                )
            else:
                report.warn(
                    "rw self-test",
                    "%d/%d 次超时，收到 0 B（疑似零长度包）"
                    % (timeouts, RW_READS),
                )

    # 6) 网卡配置备份提示
    _check_backup(report, extra)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="doctor.py",
        description=(
            "DJI Goggles N3 USB 链路体检（取代 test_mi4/test_mi4b）："
            "位宽、libusb0.dll、结构体偏移、claim 矩阵、只读通路。"
        ),
        epilog="有 FAIL 时退出码 1；设备未连接时给出 WARN 而不是 traceback。",
    )
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    ap.add_argument(
        "--no-rw", action="store_true", help="跳过只读通路自检（仍不做任何写入）",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    n3env.setup_console()

    ap = _build_parser()
    args = ap.parse_args(argv)

    report = Report()
    extra: dict = {"device_present": False, "claims": []}
    try:
        _run_checks(report, extra, no_rw=args.no_rw)
    except Exception as exc:  # noqa: BLE001 - 兜底：任何意外都转成一行 FAIL
        report.fail("internal", "%s: %s" % (type(exc).__name__, exc))

    counts = report.counts()
    rc = 0 if counts["fail"] == 0 else 1

    if args.json:
        payload = {
            "summary": counts,
            "checks": report.checks,
            "python": extra.get("python"),
            "dll": extra.get("dll"),
            "nodes": extra.get("nodes", []),
            "claims": extra.get("claims", []),
            "device_present": extra.get("device_present", False),
            "toolchain": extra.get("toolchain"),
            "backup_dir": extra.get("backup_dir"),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return rc

    text = report.render()
    if text:
        print(text)
    print()
    print("SUMMARY: %d OK / %d WARN / %d FAIL"
          % (counts["ok"], counts["warn"], counts["fail"]))
    if counts["fail"]:
        print("提示: 有 FAIL 项。设备未连接时请先插上眼镜并确认 PC/OTG 模式；"
              "claim 失败常见原因是 DJI Assistant 2 正在占用 MI4。")
    return rc


if __name__ == "__main__":
    sys.exit(main())
