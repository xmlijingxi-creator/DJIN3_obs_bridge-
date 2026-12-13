"""run_rce.py — 在 Windows 上用 libusb-win32 访问 Goggles N3 的 MI4，运行 OpenDJI 的
dji_blackbox RCE（默认 dry-run，需 --send --yes 才发送）。

用途
    把 OpenDJI 的 ``exp_blackbox_rce.py`` 的 pyusb 传输层替换为本目录的
    ``dji_usb.py``（libusb-win32 直连 MI4），并把 dji_usb 异常翻译成
    ``duml.transport.TransportError``，否则 exp 不会捕获、会直接崩。

文档
    ``09-核实与修改计划.md`` B-3；``03-root-通道.md`` §1–§3。
    参数与 dry-run 语义全部沿用 exp_blackbox_rce.py，本脚本只做传输层接线。

依赖
    ``dji_usb.py`` + ``libusb0.dll`` + vendored ``opendji_duml/``（含
    ``duml/`` 与 ``exp_blackbox_rce.py``）。仅标准库 + 上述本地代码。

用法
    python run_rce.py --probe --send --yes
    python run_rce.py --cmd "foo;id" --send --yes
    python run_rce.py --shell --send --yes      # 之后 python gsh.py "id"
    python run_rce.py --probe                  # 只看不发

日志
    默认 ``../logs/rce/blackbox-rce.{txt,jsonl}``（相对 tools 的上一级仓库根），
    不存在会自动创建；若该目录不可写则退到系统临时目录 ``n3-rce-logs``，
    绝不静默丢弃日志。也可显式 ``--log-dir`` 覆盖。
"""

from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
DEFAULT_LOG_DIR = os.path.join(REPO_ROOT, "logs", "rce")
FALLBACK_LOG_DIR = os.path.join(tempfile.gettempdir(), "n3-rce-logs")

sys.path.insert(0, os.path.join(HERE, "opendji_duml"))
sys.path.insert(0, HERE)

import dji_usb  # noqa: E402

try:
    from duml.transport import TransportError
except ImportError:
    # 兜底：若 opendji_duml 未就绪，本地定义一个同名类，语义等价（RuntimeError）。
    # 注意：此时若 exp_blackbox_rce 自己 import 到了 duml.transport，两个类会不同，
    # 但 exp 的捕获发生在它自己的 import 之后，本兜底只在 duml 包整体缺失时生效。
    class TransportError(RuntimeError):  # type: ignore[no-redef]
        """duml.transport.TransportError 的本地兜底定义。"""


# ---------------------------------------------------------------------------
# 传输层：把 dji_usb.Mi4 包装成 exp_blackbox_rce 期望的 UsbTransport 接口
# ---------------------------------------------------------------------------


class LiveTransport:
    """用 libusb-win32 直连 MI4，接口形状对齐 duml.transport.UsbTransport。"""

    def __init__(self, iface: int = dji_usb.IFACE_DUML,
                 ep_out: int = dji_usb.EP_OUT_DUML,
                 ep_in: int = dji_usb.EP_IN_DUML):
        self.iface = iface
        try:
            self.t = dji_usb.Mi4(iface=iface, ep_out=ep_out, ep_in=ep_in)
        except dji_usb.UsbError as exc:
            raise TransportError(
                "cannot open MI%d via libusb-win32: %s" % (iface, exc)
            ) from exc

    def write(self, data: bytes, timeout_ms: int = 1000) -> int:
        try:
            return self.t.write(bytes(data), timeout_ms)
        except dji_usb.UsbError as exc:
            raise TransportError("bulk OUT 0x%02x: %s" % (self.t.ep_out, exc)) from exc

    def read(self, timeout_ms: int = 100):
        # 与 duml.transport.UsbTransport.read 语义一致：超时返回 b""（不抛）。
        # exp 的 DumlClient 在截止时间内轮询 read()，如果这里对每次超时都抛
        # TransportError，命令会被误判为传输故障。
        try:
            return self.t.read(512, int(timeout_ms))
        except dji_usb.UsbTimeout:
            return b""
        except dji_usb.UsbError as exc:
            raise TransportError("bulk IN 0x%02x: %s" % (self.t.ep_in, exc)) from exc

    def close(self) -> None:
        self.t.close()

    def __enter__(self) -> "LiveTransport":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ---------------------------------------------------------------------------
# 设备探活（真实枚举 libusb0 节点）
# ---------------------------------------------------------------------------


def device_alive() -> bool:
    """真实探活：libusb0 里是否能看到 ``2ca3:0020``。异常一律视为 False。"""
    try:
        return any(
            vid == dji_usb.VID_DJI and pid == dji_usb.PID_GOGGLES_N3
            for vid, pid, _name, _ptr in dji_usb.list_devices()
        )
    except Exception:  # noqa: BLE001 - 探活函数按约定不抛，异常=不可用
        return False


# ---------------------------------------------------------------------------
# patch + 断言
# ---------------------------------------------------------------------------


def _live_find(cls, vid=None, pid=None, iface=dji_usb.IFACE_DUML,
               ep_out=dji_usb.EP_OUT_DUML, ep_in=dji_usb.EP_IN_DUML,
               on_wire=None):
    """替换 UsbTransport.find 的 classmethod 目标。"""
    return LiveTransport(iface=iface, ep_out=ep_out, ep_in=ep_in)


def _ensure_log_dir(argv: list[str]) -> str | None:
    """确保默认日志目录存在；若用户已传 --log-dir 则尊重用户值。

    默认 ``<repo>/logs/rce`` 不可写时退到系统临时目录，保证 blackbox-rce
    日志一定落盘（而不是静默退回 os.devnull）。
    """
    user_given = any(
        a == "--log-dir" or a.startswith("--log-dir=") for a in argv[1:]
    )
    if user_given:
        return None
    last_err = None
    for candidate in (DEFAULT_LOG_DIR, FALLBACK_LOG_DIR):
        try:
            os.makedirs(candidate, exist_ok=True)
        except OSError as exc:
            last_err = (candidate, exc)
            continue
        if candidate != DEFAULT_LOG_DIR:
            print(
                "[warn] 默认日志目录 %s 不可写，改用 %s"
                % (DEFAULT_LOG_DIR, candidate),
                file=sys.stderr,
            )
        return candidate
    print(
        "[warn] 无法创建日志目录 %s: %s（本次不落盘）"
        % (last_err[0] if last_err else DEFAULT_LOG_DIR,
           last_err[1] if last_err else "unknown"),
        file=sys.stderr,
    )
    return None


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    try:
        import exp_blackbox_rce as m
    except ImportError as exc:
        print(
            "error: 无法导入 exp_blackbox_rce（opendji_duml/ 缺失？）: %s" % exc,
            file=sys.stderr,
        )
        return 1

    # 1) 默认日志落盘：注入 --log-dir（用户显式给了就不覆盖）
    log_dir = _ensure_log_dir(sys.argv)
    if log_dir:
        sys.argv += ["--log-dir", log_dir]

    # 2) 把 pyusb 的查找换成 libusb-win32 直连
    m.UsbTransport.find = classmethod(_live_find)

    # 3) 断言 patch 生效，避免静默回落到 pyusb 的 UsbTransport.find
    try:
        import duml.transport as _duml_transport
    except ImportError as exc:
        print("error: 无法导入 duml.transport: %s" % exc, file=sys.stderr)
        return 1
    if getattr(m, "UsbTransport", None) is not _duml_transport.UsbTransport:
        print(
            "error: exp_blackbox_rce.UsbTransport 不是 duml.transport.UsbTransport，"
            "拒绝继续（patch 会打偏）",
            file=sys.stderr,
        )
        return 1
    patched = getattr(m.UsbTransport, "find", None)
    if getattr(patched, "__func__", None) is not _live_find:
        print(
            "error: monkeypatch 失败：UsbTransport.find 不是本地 LiveTransport "
            "classmethod，拒绝继续（否则会静默回落到 pyusb）",
            file=sys.stderr,
        )
        return 1

    # 4) 真实探活 + 传输层接管
    m.device_alive = device_alive
    return m.main()


if __name__ == "__main__":
    sys.exit(main())
