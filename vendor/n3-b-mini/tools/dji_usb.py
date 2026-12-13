"""dji_usb.py — 用 ctypes 直接调 libusb-win32(libusb0)，访问 DJI Goggles N3 的 vendor 接口。

用途
    目标设备 DJI Goggles N3：PC 模式 ``2ca3:0020``，8 个接口；DUML 走 MI_04
    （bulk OUT ``0x04`` / IN ``0x85``）。MI_03–MI_07 已绑定 libusb-win32 驱动，
    因此不用安装/替换驱动，直接 bulk 读写即可。

文档
    ``09-核实与修改计划.md`` B-1；``03-root-通道.md`` §2–§3；``04-图传管线.md``。
    隧道/DUML 协议细节见 ``sources/PROTOCOL_third-eye_partial.md`` §4。

依赖
    Windows + Python 3.9+（**必须 64 位**，指针宽度见下）+ 同目录
    ``libusb0.dll``（libusb-win32 1.2.6.0 x64）。只用标准库：
    ctypes / hashlib / os / sys / warnings。

结构体偏移（本机实测，环境相关 —— 所以每次枚举都自校验）
    ``bus->devices``          @ bus + 528
    ``usb_device.filename``   @ dev + 16    (char[1024])
    ``usb_device.descriptor`` @ dev + 1048  (18 B device descriptor)
    ``usb_device.next``       @ dev + 0
    这些值来自 libusb-win32 1.2.6.0 在特定 Windows 构建上的实测；换 DLL/OS
    会整体错位，因此读取时校验 descriptor 的 bLength/bDescriptorType，
    失败立即抛 :class:`UsbLayoutError`，绝不"猜着继续读"。

兼容性（外部代码依赖这些签名，勿改）
    ``list_devices() -> [(vid, pid, filename, ptr)]``
    ``Mi4(iface=4, ep_out=0x04, ep_in=0x85)``
    ``read(size=512, timeout_ms=200) -> bytes``（超时抛 :class:`UsbTimeout`）
    ``write(data, timeout_ms=1000) -> int``
"""

from __future__ import annotations

import ctypes as C
import hashlib
import os
import sys
import warnings

# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class UsbError(RuntimeError):
    """libusb0 调用失败（非超时的负返回码、open/claim 失败、句柄已关闭等）。"""


class UsbTimeout(UsbError):
    """bulk 传输超时（libusb0 返回码 -116 = LIBUSB_ERROR_TIMEOUT）。"""


class UsbLayoutError(UsbError):
    """结构体偏移与当前 libusb0 版本不符：继续读只会得到垃圾数据。"""


# ---------------------------------------------------------------------------
# 位宽断言：64 位才与 libusb0.dll(x64) 及实测偏移匹配
# ---------------------------------------------------------------------------

if sys.maxsize <= 2 ** 32:
    _ptr_bits = 8 * C.sizeof(C.c_void_p)
    raise UsbError(
        "dji_usb 需要 64 位 Python：当前解释器指针宽度为 %d 位，"
        "与 libusb0.dll(x64) 及本模块实测结构体偏移（usb_device 指针 8 字节）"
        "不匹配。请用 64 位 Python 运行。" % _ptr_bits
    )


# ---------------------------------------------------------------------------
# DLL 常量与加载
# ---------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
DLL = os.path.join(HERE, "libusb0.dll")

VID_DJI = 0x2CA3
PID_GOGGLES_N3 = 0x0020

IFACE_DUML = 4
EP_OUT_DUML = 0x04
EP_IN_DUML = 0x85

LIBUSB_ERROR_TIMEOUT = -116  # libusb-win32 usb.h

# 实测偏移（见模块 docstring）
BUS_DEVICES_OFF = 528
DEV_NEXT_OFF = 0
DEV_FILENAME_OFF = 16
DEV_FILENAME_MAX = 512       # 真实 char[1024]；只取前 512 已足够且越界风险更低
DEV_DESC_OFF = 1048
DEV_DESC_LEN = 18

FILENAME_PREFIX = "\\\\.\\libusb0-"  # 实际字符串：\\.\libusb0-
MAX_BUSES = 64                       # 防链表成环/偏移错乱时死循环

lib = None
DLL_LOAD_ERROR = None

try:
    if not os.path.isfile(DLL):
        DLL_LOAD_ERROR = "libusb0.dll not found: %s" % DLL
    else:
        lib = C.WinDLL(DLL)
        lib.usb_init.restype = None
        lib.usb_init.argtypes = []
        lib.usb_find_busses.restype = C.c_int
        lib.usb_find_busses.argtypes = []
        lib.usb_find_devices.restype = C.c_int
        lib.usb_find_devices.argtypes = []
        lib.usb_get_busses.restype = C.c_void_p
        lib.usb_get_busses.argtypes = []
        lib.usb_open.restype = C.c_void_p
        lib.usb_open.argtypes = [C.c_void_p]
        lib.usb_close.restype = None
        lib.usb_close.argtypes = [C.c_void_p]
        lib.usb_claim_interface.restype = C.c_int
        lib.usb_claim_interface.argtypes = [C.c_void_p, C.c_int]
        lib.usb_release_interface.restype = C.c_int
        lib.usb_release_interface.argtypes = [C.c_void_p, C.c_int]
        # 指针参数用 c_void_p：读缓冲必须写进我们自己持有的 ctypes buffer，
        # 用 c_char_p 传 bytes 只会写进临时副本，读不到数据。
        lib.usb_bulk_write.restype = C.c_int
        lib.usb_bulk_write.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.c_int, C.c_int]
        lib.usb_bulk_read.restype = C.c_int
        lib.usb_bulk_read.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.c_int, C.c_int]
        lib.usb_strerror.restype = C.c_char_p
        lib.usb_strerror.argtypes = []
except (OSError, AttributeError) as exc:  # 非 Windows 上 C.WinDLL 不存在
    lib = None
    DLL_LOAD_ERROR = "%s: %s" % (type(exc).__name__, exc)


def _require_lib() -> None:
    if lib is None:
        raise UsbError("libusb0.dll 不可用: %s" % (DLL_LOAD_ERROR or "unknown load error"))


def _strerror() -> str:
    """当前线程最近一次 libusb0 错误的文本（usb_strerror 无参数）。"""
    if lib is None:
        return "libusb0.dll unavailable"
    try:
        raw = lib.usb_strerror()
    except Exception as exc:  # noqa: BLE001 - 仅诊断用，不能让错误路径再崩
        return "usb_strerror() failed: %s" % type(exc).__name__
    if not raw:
        return "unknown error"
    return raw.decode("utf-8", "replace").rstrip("\x00")


def _raise_bulk_error(op: str, rc: int) -> None:
    """把 bulk 负返回码分类成 UsbTimeout / UsbError。"""
    err = _strerror()
    if rc == LIBUSB_ERROR_TIMEOUT:
        raise UsbTimeout("%s: rc=%d (%s)" % (op, rc, err))
    raise UsbError("%s: rc=%d (%s)" % (op, rc, err))


# ---------------------------------------------------------------------------
# 原始结构体读取 + 自校验
# ---------------------------------------------------------------------------


def _ptr(addr: int) -> int:
    """读一个指针宽度的字段（小端）。addr 为 0 时返回 0。"""
    if not addr:
        return 0
    return int.from_bytes(C.string_at(addr, C.sizeof(C.c_void_p)), "little")


def _read_filename(dev: int) -> str:
    raw = C.string_at(dev + DEV_FILENAME_OFF, DEV_FILENAME_MAX)
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


def _read_vid_pid(dev: int) -> tuple[int, int]:
    desc = C.string_at(dev + DEV_DESC_OFF, DEV_DESC_LEN)
    if len(desc) < DEV_DESC_LEN or desc[0] != 18 or desc[1] != 1:
        head = desc[:8].hex() if len(desc) >= 8 else desc.hex()
        raise UsbLayoutError(
            "usb_device.descriptor @ dev+%d 校验失败: bLength=%s bDescriptorType=%s "
            "first8=%s。偏移量与该 libusb0 版本不符（期望 bLength=18/type=1）。"
            % (
                DEV_DESC_OFF,
                desc[0] if len(desc) > 0 else "?",
                desc[1] if len(desc) > 1 else "?",
                head,
            )
        )
    return (
        int.from_bytes(desc[8:10], "little"),
        int.from_bytes(desc[10:12], "little"),
    )


def list_devices() -> list[tuple[int, int, str, int]]:
    """枚举 libusb0 当前所有节点，返回 ``[(vid, pid, filename, ptr)]``。

    ``ptr`` 是 ``struct usb_device *``，只在本进程内可直接传给 ``usb_open``。
    任何结构体越界/不一致都会抛 :class:`UsbLayoutError`。
    """
    _require_lib()
    lib.usb_init()
    lib.usb_find_busses()
    lib.usb_find_devices()

    out: list[tuple[int, int, str, int]] = []
    bus = lib.usb_get_busses()
    seen_buses: set[int] = set()
    while bus:
        if bus in seen_buses:
            raise UsbLayoutError("bus 链表成环 @ %#x：偏移量与该 libusb0 版本不符" % bus)
        seen_buses.add(bus)
        if len(seen_buses) > MAX_BUSES:
            raise UsbLayoutError(
                "bus 链表长度 > %d：偏移量与该 libusb0 版本不符" % MAX_BUSES
            )
        dev = _ptr(bus + BUS_DEVICES_OFF)
        seen_devs: set[int] = set()
        while dev:
            if dev in seen_devs:
                raise UsbLayoutError(
                    "device 链表成环 @ %#x：偏移量与该 libusb0 版本不符" % dev
                )
            seen_devs.add(dev)
            vid, pid = _read_vid_pid(dev)
            out.append((vid, pid, _read_filename(dev), dev))
            dev = _ptr(dev + DEV_NEXT_OFF)
        bus = _ptr(bus)  # usb_bus.next @ +0
    return out


def verify_layout() -> list[tuple[int, int, str, int]]:
    """布局自检：枚举节点并校验实测偏移仍成立。失败抛 :class:`UsbLayoutError`。

    校验项：至少 1 个节点；能读到 VID ``0x2ca3``；``filename`` 以
    ``\\\\.\\libusb0-`` 开头。任何一项失败都说明偏移量与当前 libusb0 版本不符。
    """
    nodes = list_devices()
    if not nodes:
        raise UsbLayoutError(
            "枚举到 0 个 libusb0 节点：设备未连接，或 bus->devices 偏移"
            "（当前 %d）与该 libusb0 版本不符。" % BUS_DEVICES_OFF
        )
    if not any(vid == VID_DJI for vid, _pid, _name, _p in nodes):
        raise UsbLayoutError(
            "枚举到 %d 个节点但读不到 VID 0x%04x：偏移量与该 libusb0 版本不符。"
            % (len(nodes), VID_DJI)
        )
    for _vid, _pid, name, _p in nodes:
        if not name.startswith(FILENAME_PREFIX):
            raise UsbLayoutError(
                "节点 filename=%r 不以 %r 开头：偏移量与该 libusb0 版本不符。"
                % (name, FILENAME_PREFIX)
            )
    return nodes


def probe_claims(ifaces: tuple[int, ...] = (3, 4, 5, 6, 7)) -> list[dict]:
    """体检用：逐节点 open，并记录每个接口的 claim rc。不保留任何句柄。"""
    _require_lib()
    rows: list[dict] = []
    for vid, pid, name, ptr in list_devices():
        if not (vid == VID_DJI and pid == PID_GOGGLES_N3):
            continue
        row: dict = {"filename": name, "vid": vid, "pid": pid, "ptr": ptr,
                     "open_rc": None, "claims": {}, "errors": {}}
        h = lib.usb_open(ptr)
        if not h:
            row["open_rc"] = -1
            row["errors"]["open"] = _strerror()
            rows.append(row)
            continue
        row["open_rc"] = 0
        claimed: list[int] = []
        try:
            for itf in ifaces:
                rc = lib.usb_claim_interface(h, itf)
                row["claims"][itf] = rc
                if rc == 0:
                    claimed.append(itf)
                else:
                    row["errors"][itf] = _strerror()
        finally:
            for itf in claimed:
                try:
                    lib.usb_release_interface(h, itf)
                except Exception as exc:  # noqa: BLE001 - 体检路径，记录而非抛
                    row["errors"]["release_%d" % itf] = type(exc).__name__
            try:
                lib.usb_close(h)
            except Exception as exc:  # noqa: BLE001
                row["errors"]["close"] = type(exc).__name__
        rows.append(row)
    return rows


def info() -> dict:
    """返回库/设备信息快照（不抛异常）：dll / sha256 / nodes / layout_ok。"""
    try:
        with open(DLL, "rb") as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
    except Exception:  # noqa: BLE001 - sha256 失败按需求返回 None
        sha = None
    try:
        nodes = [
            {"vid": vid, "pid": pid, "filename": name, "ptr": ptr}
            for vid, pid, name, ptr in list_devices()
        ]
    except UsbError:
        nodes = []
    layout_ok = False
    try:
        verify_layout()
        layout_ok = True
    except UsbError:
        layout_ok = False
    return {"dll": DLL, "sha256": sha, "nodes": nodes, "layout_ok": layout_ok}


# ---------------------------------------------------------------------------
# MI4 句柄
# ---------------------------------------------------------------------------


class Mi4:
    """MI_04（DUML 接口）的 libusb0 句柄，支持 ``with``。"""

    def __init__(self, iface: int = IFACE_DUML, ep_out: int = EP_OUT_DUML,
                 ep_in: int = EP_IN_DUML):
        _require_lib()
        self.iface = iface
        self.ep_out = ep_out
        self.ep_in = ep_in
        self.h = None
        self.path = None
        self._claimed = False
        self._closed = False
        # 每个候选节点的 claim 结果，全部失败时逐节点打印
        self.claim_attempts: list[tuple[str, object, str]] = []

        cand = [
            n for n in list_devices()
            if n[0] == VID_DJI and n[1] == PID_GOGGLES_N3
        ]
        if not cand:
            raise UsbError(
                "未发现 %04x:%04x 的 libusb0 节点：眼镜未插/不在 PC 模式/"
                "MI_03–MI_07 未绑定 libusb-win32 驱动。当前节点: %r"
                % (VID_DJI, PID_GOGGLES_N3, [n[2] for n in list_devices()])
            )

        # libusb-win32 每个复合接口暴露为一个独立 usb_device 节点；用
        # "能否 claim 目标接口" 定位 MI4，而不是猜文件名。
        for _vid, _pid, name, ptr in cand:
            h = lib.usb_open(ptr)
            if not h:
                self.claim_attempts.append((name, None, _strerror()))
                continue
            rc = lib.usb_claim_interface(h, iface)
            if rc == 0:
                self.claim_attempts.append((name, 0, "ok"))
                self.path, self.h = name, h
                self._claimed = True
                return
            self.claim_attempts.append((name, rc, _strerror()))
            try:
                lib.usb_close(h)
            except Exception as exc:  # noqa: BLE001 - 已在失败路径，继续尝试下一个节点
                self.claim_attempts.append((name, rc, "close failed: %s" % type(exc).__name__))

        detail = "\n".join(
            "  node=%r rc=%s strerror=%r" % (name, rc, err)
            for name, rc, err in self.claim_attempts
        )
        raise UsbError(
            "没有任何 libusb0 节点接受接口 %d 的 claim（DJI Assistant 2 可能正占用 MI4）。"
            "\n逐节点结果:\n%s" % (iface, detail)
        )

    # -- io ----------------------------------------------------------------

    def _ensure_open(self) -> None:
        if self.h is None:
            raise UsbError("MI%d 句柄已关闭或未打开" % self.iface)

    def read_raw(self, size: int = 512, timeout_ms: int = 200) -> tuple[bytes, int]:
        """一次 bulk IN，返回 ``(data, rc)``；rc<0 原样返回，供诊断脚本使用。"""
        self._ensure_open()
        if size <= 0:
            raise ValueError("read_raw size must be > 0")
        buf = C.create_string_buffer(size)
        rc = lib.usb_bulk_read(
            self.h, self.ep_in, C.cast(buf, C.c_void_p), size, int(timeout_ms)
        )
        if rc > 0:
            return buf.raw[:rc], rc
        return b"", rc

    def read(self, size: int = 512, timeout_ms: int = 200) -> bytes:
        """一次 bulk IN。超时抛 :class:`UsbTimeout`（不再返回 ``b""``）。

        返回 ``b""`` 只表示合法的零长度包（ZLP），不是超时。
        """
        data, rc = self.read_raw(size, timeout_ms)
        if rc < 0:
            _raise_bulk_error("bulk IN ep=0x%02x" % self.ep_in, rc)
        return data

    def write(self, data: bytes, timeout_ms: int = 1000) -> int:
        """一次 bulk OUT；短写（n != len(data)）抛 :class:`UsbError`。"""
        self._ensure_open()
        payload = bytes(data)
        if not payload:
            raise UsbError("bulk OUT: 拒绝写空数据")
        wbuf = C.create_string_buffer(payload, len(payload))
        n = lib.usb_bulk_write(
            self.h, self.ep_out, C.cast(wbuf, C.c_void_p), len(payload), int(timeout_ms)
        )
        if n < 0:
            _raise_bulk_error("bulk OUT ep=0x%02x" % self.ep_out, n)
        if n != len(payload):
            raise UsbError(
                "bulk OUT 短写: wrote %d/%d bytes (%s)"
                % (n, len(payload), _strerror())
            )
        return n

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        """release + close，各自独立；失败 warn 而不是静默吞掉。幂等。"""
        if self._closed:
            return
        self._closed = True
        h = self.h
        self.h = None
        self._claimed = False
        if lib is None or not h:
            return
        try:
            rc = lib.usb_release_interface(h, self.iface)
            if rc != 0:
                warnings.warn(
                    "usb_release_interface(MI%d) rc=%d (%s)"
                    % (self.iface, rc, _strerror())
                )
        except Exception as exc:  # noqa: BLE001 - 关闭路径必须继续走完
            warnings.warn(
                "usb_release_interface(MI%d) raised %s: %s"
                % (self.iface, type(exc).__name__, exc)
            )
        try:
            lib.usb_close(h)
        except Exception as exc:  # noqa: BLE001
            warnings.warn(
                "usb_close(MI%d) raised %s: %s"
                % (self.iface, type(exc).__name__, exc)
            )

    def __enter__(self) -> "Mi4":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
