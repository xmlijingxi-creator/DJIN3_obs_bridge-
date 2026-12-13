# SPDX-License-Identifier: AGPL-3.0-or-later
"""终端层：VT 开启 / 尺寸 / 颜色 / 宽字符对齐 / 面板绘制 / 按键读取。

设计约束（很关键，别随手改）：
* **只用标准库**，不依赖 rich / textual / colorama —— 目标机器上什么都可能没装。
* 边框一律用 ASCII（`+ - |`），不用 `─│┌┐`：制表符和 `·→≥` 在 CJK 字体里是
  East_Asian_Width=A（"不确定宽度"），同一行在不同控制台上可能宽 1 或宽 2，
  一旦如此整块面板的右边框就会错位。为此还额外做了一层兜底：`_sanitize()`
  把残留的不确定宽度字符换成 ASCII 等价物。
* 每行按**显示宽度**补齐到正好 W，并关闭自动换行（`\\x1b[?7l`），保证满屏重绘
  不会因为某行超宽而滚屏。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
import unicodedata
from dataclasses import dataclass

RESET = "\x1b[0m"
_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# 256 色兼容性一般，这里只用 16 色（Windows conhost / WT / ssh 都能显示）。
THEME: dict[str, str] = {
    "title": "\x1b[1;97m",     # 标题：加粗亮白，不用底色（conhost 里大片底色很吵）
    "bar": "\x1b[97;100m",
    "dim": "\x1b[90m",
    "ok": "\x1b[92m",
    "warn": "\x1b[93m",
    "err": "\x1b[91m",
    "accent": "\x1b[96m",
    "sel": "\x1b[1;96m",       # 选中：加粗亮青前景（配 "> " 标记，无底色）
    "head": "\x1b[1;96m",
    "key": "\x1b[1;93m",
    "box": "\x1b[90m",
    "run": "\x1b[1;95m",       # 运行中：亮品红前景
}

_MONO_BACKUP = dict(THEME)
_MONO_RESET = RESET


def set_mono(flag: bool = True) -> None:
    """关掉所有颜色/高亮（某些终端配色下 16 色很刺眼，或纯 ASCII 环境更好读）。

    只关颜色，光标控制（进/退 alternate screen）仍然需要转义序列。
    """
    global RESET
    for key in THEME:
        THEME[key] = "" if flag else _MONO_BACKUP[key]
    RESET = "" if flag else _MONO_RESET


class ConsoleUnsupported(RuntimeError):
    """既不是控制台、也没有可用的渲染方式。"""


# ---------------------------------------------------------------------------
# Win32 兜底渲染：完全不依赖 VT 转义序列
# ---------------------------------------------------------------------------

import ctypes as _C
from ctypes import wintypes as _W

_k32 = _C.windll.kernel32 if os.name == "nt" else None


class _COORD(_C.Structure):
    _fields_ = [("X", _C.c_short), ("Y", _C.c_short)]


class _SMALL_RECT(_C.Structure):
    _fields_ = [("Left", _C.c_short), ("Top", _C.c_short),
                ("Right", _C.c_short), ("Bottom", _C.c_short)]


class _CSBI(_C.Structure):
    _fields_ = [("dwSize", _COORD), ("dwCursorPosition", _COORD),
                ("wAttributes", _W.WORD), ("srWindow", _SMALL_RECT),
                ("dwMaximumWindowSize", _COORD)]


class _CONSOLE_CURSOR_INFO(_C.Structure):
    _fields_ = [("dwSize", _W.DWORD), ("bVisible", _W.BOOL)]


def _declare_api() -> None:
    """声明 Win32 函数签名。

    必须声明：像 COORD 这种按值传递的小结构体，不声明 argtypes 时 ctypes 会把
    结构体**地址**当参数传进去（表现为坐标错乱、或 access violation），
    然后整条 Win32 绘制路径静默失败 —— 之前正是这个原因。
    """
    if _k32 is None:
        return
    H, B, D, WD = _W.HANDLE, _W.BOOL, _W.DWORD, _W.WORD
    PD = _C.POINTER(_W.DWORD)
    table = {
        "FillConsoleOutputCharacterW": ([H, _W.WCHAR, D, _COORD, PD], B),
        "FillConsoleOutputAttribute": ([H, WD, D, _COORD, PD], B),
        "WriteConsoleOutputCharacterW": ([H, _W.LPCWSTR, D, _COORD, PD], B),
        "WriteConsoleOutputAttribute": ([H, _C.POINTER(WD), D, _COORD, PD], B),
        "ReadConsoleOutputCharacterW": ([H, _C.POINTER(_W.WCHAR), D, _COORD, PD], B),
        "ReadConsoleOutputAttribute": ([H, _C.POINTER(WD), D, _COORD, PD], B),
        "SetConsoleCursorPosition": ([H, _COORD], B),
        "GetConsoleScreenBufferInfo": ([H, _C.POINTER(_CSBI)], B),
        "SetConsoleScreenBufferSize": ([H, _COORD], B),
        "SetConsoleWindowInfo": ([H, B, _C.POINTER(_SMALL_RECT)], B),
        "GetConsoleMode": ([H, PD], B),
        "SetConsoleMode": ([H, D], B),
        "GetConsoleCursorInfo": ([H, _C.POINTER(_CONSOLE_CURSOR_INFO)], B),
        "SetConsoleCursorInfo": ([H, _C.POINTER(_CONSOLE_CURSOR_INFO)], B),
        "WriteConsoleW": ([H, _W.LPCWSTR, D, PD, _C.c_void_p], B),
    }
    for name, (args, res) in table.items():
        fn = getattr(_k32, name, None)
        if fn is None:
            continue
        try:
            fn.argtypes = args
            fn.restype = res
        except Exception:                                      # noqa: BLE001
            pass


_declare_api()
_last_draw_error = ""


def _stdout_handle():
    return _k32.GetStdHandle(-11)


def _window_info() -> tuple[int, int, int, int] | None:
    """(left, top, width, height) —— **可视窗口**在缓冲区里的位置。

    关键：控制台缓冲区常常是 120x9001，而窗口只显示其中 30 行。所有 Win32
    绘制都必须加 srWindow 的偏移，否则画到缓冲区顶部（不可见），屏幕上
    保持的是滚动区的旧内容 —— 这正是"画了但看不到/满屏旧字"的根因。
    """
    if _k32 is None:
        return None
    info = _CSBI()
    try:
        if not _k32.GetConsoleScreenBufferInfo(_stdout_handle(), _C.byref(info)):
            return None
    except Exception:                                          # noqa: BLE001
        return None
    left, top = info.srWindow.Left, info.srWindow.Top
    w = info.srWindow.Right - left + 1
    h = info.srWindow.Bottom - top + 1
    if w <= 0 or h <= 0:
        return None
    return left, top, w, h


def _window_size() -> tuple[int, int] | None:
    info = _window_info()
    return (info[2], info[3]) if info else None


def _legacy_paint(rows: list[str]) -> bool:
    """用 Win32 API 整屏重绘（无转义序列、无颜色）。返回 False 表示不可用。"""
    if _k32 is None:
        return False
    info = _window_info()
    if info is None:
        return False
    left, top, width, height = info
    h = _stdout_handle()
    written = _W.DWORD(0)
    cells = _C.c_uint(width * height)
    origin = _COORD(left, top)
    try:
        _k32.FillConsoleOutputCharacterW(h, _C.c_wchar(" "), cells,
                                         origin, _C.byref(written))
        _k32.FillConsoleOutputAttribute(h, 7, cells, origin, _C.byref(written))
        for y in range(min(height, len(rows))):
            line = clip(_CSI_RE.sub("", rows[y]), width)
            _k32.WriteConsoleOutputCharacterW(h, line, len(line),
                                              _COORD(left, top + y),
                                              _C.byref(written))
    except Exception:                                          # noqa: BLE001
        return False
    return True


# SGR 前景色 → Win32 字符属性（低 4 位前景，高 4 位背景）
_SGR_COLORS = {
    30: 0, 31: 4, 32: 2, 33: 6, 34: 1, 35: 5, 36: 3, 37: 7,
    90: 8, 91: 12, 92: 10, 93: 14, 94: 9, 95: 13, 96: 11, 97: 15,
}
_DEFAULT_ATTR = 7


def _ansi_to_cells(line: str) -> tuple[str, list[int]]:
    """把一行 ANSI 文本拆成 (纯文本, 每个显示格子的字符属性)。

    CJK 占两格，所以属性也要重复一份 —— Win32 的 WriteConsoleOutputAttribute
    是按**格子**而不是按字符计算的。
    """
    text: list[str] = []
    attrs: list[int] = []
    cur = _DEFAULT_ATTR
    i = 0
    while i < len(line):
        m = _CSI_RE.match(line, i)
        if m:
            seq = m.group()
            if seq.endswith("m"):
                body = seq[2:-1]
                try:
                    codes = [int(x) for x in body.split(";") if x] or [0]
                except ValueError:
                    codes = [0]
                for c in codes:
                    if c == 0:
                        cur = _DEFAULT_ATTR
                    elif c == 1:
                        cur |= 0x08
                    elif c == 39:
                        cur = (cur & 0xF0) | _DEFAULT_ATTR
                    elif c in _SGR_COLORS:
                        cur = (cur & 0xF0) | _SGR_COLORS[c]
            i = m.end()
            continue
        ch = line[i]
        text.append(ch)
        attrs.append(cur)
        if ch_width(ch) == 2:
            attrs.append(cur)
        i += 1
    return "".join(text), attrs


def _win32_draw(lines: list[str], prev: list[str] | None,
                width: int, height: int) -> bool:
    """逐行写字符 + 字符属性；只重画变化的行（行级 diff，不闪）。

    坐标一律加 srWindow 偏移：控制台缓冲区通常比窗口高得多，写绝对行 0..N
    会画到可视区外面。
    """
    global _last_draw_error
    if _k32 is None:
        return False
    info = _window_info()
    if info is None:
        return False
    left, top, win_w, win_h = info
    width = min(width, win_w)
    height = min(height, win_h)
    h = _stdout_handle()
    written = _W.DWORD(0)
    try:
        for y in range(min(height, len(lines))):
            raw = lines[y]
            if prev is not None and y < len(prev) and prev[y] == raw:
                continue
            text, attrs = _ansi_to_cells(raw)
            text = clip(text, width)
            cells = dwidth(text)
            if cells < width:                     # 补空格，覆盖上一次的残留
                text += " " * (width - cells)
                attrs += [_DEFAULT_ATTR] * (width - cells)
            attrs = attrs[:width]
            if len(attrs) < width:
                attrs += [_DEFAULT_ATTR] * (width - len(attrs))
            if not _k32.WriteConsoleOutputCharacterW(h, text, len(text),
                                                     _COORD(left, top + y),
                                                     _C.byref(written)):
                raise OSError(f"WriteConsoleOutputCharacterW row {y} failed")
            arr = (_W.WORD * len(attrs))(*attrs)
            if not _k32.WriteConsoleOutputAttribute(h, arr, len(attrs),
                                                    _COORD(left, top + y),
                                                    _C.byref(written)):
                raise OSError(f"WriteConsoleOutputAttribute row {y} failed")
    except Exception as exc:                                   # noqa: BLE001
        _last_draw_error = repr(exc)
        return False
    return True


def _cursor_visible(show: bool) -> None:
    if _k32 is None:
        return
    try:
        info = _CONSOLE_CURSOR_INFO()
        h = _stdout_handle()
        if _k32.GetConsoleCursorInfo(h, _C.byref(info)):
            info.bVisible = bool(show)
            _k32.SetConsoleCursorInfo(h, _C.byref(info))
    except Exception:                                          # noqa: BLE001
        pass

# East_Asian_Width=A（不确定）字符 → ASCII 等价物。只在显示前做，不改数据。
_SAFE = {
    "\u00b7": "-",     # ·
    "\u2022": "-",     # •
    "\u25b8": ">",     # ▸
    "\u25b9": ">",     # ▹
    "\u2192": "->",    # →
    "\u2190": "<-",    # ←
    "\u2191": "^",     # ↑
    "\u2193": "v",     # ↓
    "\u2713": "+",     # ✓
    "\u2714": "+",     # ✔
    "\u2717": "x",     # ✗
    "\u00d7": "x",     # ×
    "\u2500": "-",     # ─
    "\u2502": "|",     # │
    "\u2026": "...",   # …
    "\u2265": ">=",    # ≥
    "\u2264": "<=",    # ≤
    "\u2248": "~",     # ≈
    "\u2605": "*",     # ★
    "\u25cf": "o",     # ●
    "\u25cb": "o",     # ○
    "\u25c6": "*",     # ◆
    "\u25a0": "#",     # ■
    "\u27e6": "[",     # ⟦
    "\u27e7": "]",     # ⟧
    "\u21b3": ">",     # ↳
    "\u2023": ">",     # ‣
    "\u2014": "-",     # —
    "\u2013": "-",     # –
    "\u00b1": "+/-",   # ±
    "\u00b0": "deg",   # °
}

_MIN_W = 76
_MIN_H = 22


def ch_width(ch: str) -> int:
    """单个字符的终端显示宽度（0 / 1 / 2）。"""
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def dwidth(text: str) -> int:
    """忽略 ANSI 转义后的显示宽度。"""
    return sum(ch_width(c) for c in _CSI_RE.sub("", text))


def _sanitize(text: str) -> str:
    """清理控制字符，但**必须原样保留 ANSI 转义序列**。

    这里曾经把 ESC(0x1B) 当"控制字符"替换成空格，导致 `\\x1b[1;97m` 变成
    字面量 ` [1;97m` 打到屏幕上 —— 看起来就像"终端不支持 ANSI"，
    实际是本函数把序列的引导字节吃掉了。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        m = _CSI_RE.match(text, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        c = text[i]
        rep = _SAFE.get(c)
        if rep is not None:
            out.append(rep)
        elif c == "\t":
            out.append("    ")
        elif c < " ":
            out.append(" ")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def clip(text: str, width: int) -> str:
    """按显示宽度截断，保留 ANSI 序列。"""
    if width <= 0:
        return ""
    out: list[str] = []
    acc = 0
    i = 0
    n = len(text)
    while i < n:
        m = _CSI_RE.match(text, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        c = text[i]
        w = ch_width(c)
        if acc + w > width:
            break
        out.append(c)
        acc += w
        i += 1
    return "".join(out)


def pad(text: str, width: int, align: str = "left") -> str:
    """截断/补齐到正好 width 个显示列。"""
    body = clip(text, width)
    gap = width - dwidth(body)
    if gap <= 0:
        return body
    if align == "right":
        return " " * gap + body
    if align == "center":
        left = gap // 2
        return " " * left + body + " " * (gap - left)
    return body + " " * gap


def wrap(text: str, width: int, indent: str = "") -> list[str]:
    """按显示宽度折行：中文逐字断行，ASCII 单词尽量不拆。

    注意：任何分支都必须让 i 前进或让 cur 变短，否则会死循环
    （曾经因为"把尾部单词挪到下一行"后仍然放不下，原地打转把内存吃满）。
    """
    if width <= 1:
        return [text]
    lines: list[str] = []
    for para in _sanitize(text).split("\n"):
        if not para:
            lines.append(indent)
            continue
        cur = indent
        acc = dwidth(indent)
        i = 0
        while i < len(para):
            c = para[i]
            w = ch_width(c)
            if acc + w <= width:
                cur += c
                acc += w
                i += 1
                continue
            if not cur.strip():
                # 当前行还只有缩进：硬塞一个字符，保证前进
                cur += c
                acc += w
                i += 1
                lines.append(cur)
                cur = indent
                acc = dwidth(indent)
                continue
            cut = cur.rfind(" ")
            tail = cur[cut + 1:] if cut >= len(indent) else ""
            if (c.isascii() and tail and tail.isascii()
                    and dwidth(tail) + w <= width):
                # 把最后一个 ASCII 单词整体挪到下一行；这里 cur 一定变短
                lines.append(cur[:cut])
                cur = indent + tail
                acc = dwidth(cur)
                continue
            lines.append(cur)
            cur = indent
            acc = dwidth(indent)
        lines.append(cur)
    return lines


# ---------------------------------------------------------------------------
# 面板拼装
# ---------------------------------------------------------------------------


def hline(width: int, left: str = "+", mid: str = "-", right: str = "+") -> str:
    return left + mid * max(0, width - 2) + right


def box(title: str, body: list[str], width: int, height: int,
        style: str = "box", title_style: str = "head") -> list[str]:
    """返回正好 height 行、每行正好 width 列的 ASCII 边框面板。"""
    width = max(4, width)
    height = max(3, height)
    inner = width - 2
    head = hline(width)
    if title:
        t = " " + clip(title, inner - 2) + " "
        fill = max(0, inner - 1 - dwidth(t))
        top = (THEME[style] + "+-" + RESET + THEME[title_style] + t + RESET
               + THEME[style] + "-" * fill + "+" + RESET)
    else:
        top = THEME[style] + head + RESET
    out = [top]
    rows = height - 2
    body = body[:rows]
    for i in range(rows):
        text = body[i] if i < len(body) else ""
        out.append(THEME[style] + "|" + RESET + pad(text, inner)
                   + THEME[style] + "|" + RESET)
    out.append(THEME[style] + head + RESET)
    return out


def hstack(panels: list[list[str]], widths: list[int]) -> list[str]:
    """把若干等高的面板横排拼成整行。"""
    if not panels:
        return []
    height = max(len(p) for p in panels)
    out = []
    for r in range(height):
        parts = []
        for p, w in zip(panels, widths):
            row = p[r] if r < len(p) else " " * w
            parts.append(pad(row, w))
        out.append("".join(parts))
    return out


def status_text(segs: list[tuple[str, str, str]]) -> str:
    """状态条文本（不含尾部补齐），便于先量宽度再决定丢哪些项。"""
    parts = []
    for label, value, tone in segs:
        parts.append(THEME["dim"] + label + RESET + " " + THEME.get(tone, "") + value + RESET)
    sep = " " + THEME["dim"] + "|" + RESET + "  "
    return "  " + sep.join(parts)


def status_line(segs: list[tuple[str, str, str]], width: int) -> str:
    """segments: (label, value, tone)"""
    return pad(status_text(segs), width)


def keys_fit(entries: list[tuple[str, str]], width: int) -> str:
    """按键栏：按优先级逐个加，放不下就停（而不是把提示截成半句）。"""
    parts: list[str] = []
    used = 2
    for key, label in entries:
        seg = THEME["key"] + key + RESET + " " + THEME["dim"] + label + RESET
        w = dwidth(seg) + (2 if parts else 0)
        if used + w > width:
            break
        parts.append(seg)
        used += w
    return pad("  " + "  ".join(parts) if parts else "", width)


# ---------------------------------------------------------------------------
# 按键
# ---------------------------------------------------------------------------

_UP = "up"
_DOWN = "down"
_LEFT = "left"
_RIGHT = "right"
_PGUP = "pgup"
_PGDN = "pgdn"
_HOME = "home"
_END = "end"
_ENTER = "enter"
_ESC = "esc"
_TAB = "tab"
_BACKSPACE = "backspace"
_DELETE = "delete"


@dataclass(frozen=True)
class Key:
    name: str          # 'char' 或上面那些特殊名
    ch: str = ""

    @property
    def is_char(self) -> bool:
        return self.name == "char"


_WIN_ARROWS = {
    "H": _UP, "P": _DOWN, "K": _LEFT, "M": _RIGHT,
    "I": _PGUP, "Q": _PGDN, "G": _HOME, "O": _END,
    "S": _DELETE,
}

# 对外别名（app 层只碰这些，不用记下划线名字）
UP, DOWN, LEFT, RIGHT = _UP, _DOWN, _LEFT, _RIGHT
PGUP, PGDN = _PGUP, _PGDN
HOME, END, ENTER, ESC, TAB = _HOME, _END, _ENTER, _ESC, _TAB
BACKSPACE, DELETE = _BACKSPACE, _DELETE


class Console:
    """控制台句柄。snapshot 模式下不碰真实终端，只用于离屏渲染。"""

    def __init__(self, snapshot_size: tuple[int, int] | None = None,
                 snapshot: bool = False, force_legacy: bool = False,
                 force_vt: bool = False) -> None:
        self.snapshot = snapshot
        self._fixed = snapshot_size
        self._restored = False
        self._pending: list[Key] = []
        self._prev: list[str] | None = None
        self._last = ""
        self.force_vt = force_vt
        self.render_mode = "vt"          # vt | win32 | none
        self.width, self.height = _MIN_W, _MIN_H
        self.raw_w, self.raw_h = _MIN_W, _MIN_H
        if snapshot:
            self.width, self.height = snapshot_size or (120, 36)
            self.raw_w, self.raw_h = self.width, self.height
        else:
            self._setup_win()

    # -- 终端准备/恢复 --------------------------------------------------
    def _setup_win(self) -> None:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass
        self.is_console = False
        self.vt_ok = False
        mode_ok = False
        if os.name == "nt":
            try:
                import ctypes

                k32 = ctypes.windll.kernel32
                h_out = k32.GetStdHandle(-11)
                mode = ctypes.c_uint32()
                if h_out and k32.GetConsoleMode(h_out, ctypes.byref(mode)):
                    self.is_console = True
                    k32.SetConsoleOutputCP(65001)
                    k32.SetConsoleCP(65001)
                    # ENABLE_PROCESSED_OUTPUT | ENABLE_VIRTUAL_TERMINAL_PROCESSING
                    mode_ok = bool(k32.SetConsoleMode(h_out, mode.value | 0x0001 | 0x0004))
            except Exception:                                  # noqa: BLE001
                mode_ok = False
        else:
            try:
                self.is_console = bool(sys.stdout.isatty())
            except Exception:                                  # noqa: BLE001
                self.is_console = False
            mode_ok = self.is_console

        # SetConsoleMode 会"报告成功"但某些终端并不真的解释 VT（实测踩过），
        # 所以这里再发一个 DSR 请求，**以终端是否回应为准**。
        # 优先 VT（有 alternate screen，退出干净）；探测失败才降级 Win32 直绘。
        # 注意：探测必须是真的写一个带色字符再回读属性 —— 见 _probe_vt。
        self.vt_ok = False
        if os.name == "nt":
            have_console = _window_size() is not None
            if mode_ok and self.force_vt:
                self.vt_ok = True
            elif mode_ok:
                self.vt_ok = self._probe_vt()
            self.render_mode = "vt" if self.vt_ok else (
                "win32" if have_console else "none")
        else:
            self.vt_ok = bool(mode_ok)
            self.render_mode = "vt" if mode_ok else "none"
        self.size()

    def _probe_vt(self) -> bool:
        """判断终端是否**真的**解释 ANSI 颜色。

        协议探测（DSR）不可靠：实测 conhost 会接受 ENABLE_VIRTUAL_TERMINAL_PROCESSING、
        会回应 ESC[6n，却把 ESC[1;97m 当普通字符打进缓冲区。所以这里做功能探测：
        写一个带颜色的字符，回读该格子的**控制台属性**——属性变了才算 VT 生效。
        """
        if _k32 is None:
            return False
        h = _stdout_handle()
        csbi = _CSBI()
        if not _k32.GetConsoleScreenBufferInfo(h, _C.byref(csbi)):
            return False
        pos = csbi.dwCursorPosition
        default_attr = csbi.wAttributes
        written = _W.DWORD(0)
        before = _C.create_unicode_buffer(2)
        _k32.ReadConsoleOutputCharacterW(h, before, 1, pos, _C.byref(written))
        try:
            sys.stdout.write("\x1b[91mX\x1b[0m")
            sys.stdout.flush()
        except Exception:                                      # noqa: BLE001
            return False
        time.sleep(0.04)
        after = _C.create_unicode_buffer(2)
        attr = _W.WORD(0)
        _k32.ReadConsoleOutputCharacterW(h, after, 1, pos, _C.byref(written))
        _k32.ReadConsoleOutputAttribute(h, _C.byref(attr), 1, pos, _C.byref(written))
        # 还原那个格子（通常是空格），并把光标放回去
        try:
            _k32.WriteConsoleW(h, before.value or " ", 1, _C.byref(written), None)
        except Exception:                                      # noqa: BLE001
            pass
        _k32.SetConsoleCursorPosition(h, pos)
        ok = (after.value == "X") and (attr.value != default_attr)
        return bool(ok)

    def diagnose(self) -> dict:
        """给 `--diag` 用：把"为什么画不出来"的事实收集齐。"""
        info: dict = {
            "os": os.name,
            "stdout_isatty": False,
            "is_console": getattr(self, "is_console", False),
            "vt_enabled": getattr(self, "vt_ok", False),
            "render_mode": getattr(self, "render_mode", "?"),
            "python": sys.version.split()[0],
            "size": (self.raw_w, self.raw_h),
            "layout_size": (self.width, self.height),
            "codepage": None,
            "font": None,
            "font_size": None,
        }
        try:
            info["stdout_isatty"] = bool(sys.stdout.isatty())
        except Exception:                                      # noqa: BLE001
            pass
        if os.name != "nt":
            return info
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.windll.kernel32
            info["codepage"] = int(k32.GetConsoleOutputCP())

            class COORD(ctypes.Structure):
                _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

            class FONT_EX(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("nFont", wintypes.DWORD),
                            ("dwFontSize", COORD), ("FontFamily", wintypes.UINT),
                            ("FontWeight", wintypes.UINT),
                            ("FaceName", ctypes.c_wchar * 32)]

            h_out = k32.GetStdHandle(-11)
            f = FONT_EX()
            f.cbSize = ctypes.sizeof(FONT_EX)
            if k32.GetCurrentConsoleFontEx(h_out, False, ctypes.byref(f)):
                info["font"] = f.FaceName
                info["font_size"] = (f.dwFontSize.X, f.dwFontSize.Y)
        except Exception:                                      # noqa: BLE001
            pass
        return info

    def size(self) -> tuple[int, int]:
        if self._fixed:
            # 离屏渲染：严格按给定尺寸，不做最小尺寸夹取（否则没法测极小终端）
            self.raw_w, self.raw_h = self._fixed
            self.width, self.height = self._fixed
            return self._fixed
        ws = _window_size()
        if ws is None:
            try:
                ts = shutil.get_terminal_size((120, 40))
                ws = (ts.columns, ts.lines)
            except Exception:                                  # noqa: BLE001
                ws = (120, 40)
        # 原始尺寸用于判断"是否太小"；布局尺寸夹到最小值，避免算出负数
        self.raw_w, self.raw_h = ws
        self.width = max(_MIN_W, ws[0])
        self.height = max(_MIN_H, ws[1])
        return self.width, self.height

    def too_small(self) -> bool:
        return self.raw_w < _MIN_W or self.raw_h < _MIN_H

    def enter(self) -> None:
        if self.snapshot:
            return
        if self.render_mode == "none":
            raise ConsoleUnsupported(
                "既不是可用的控制台，也没法用 Win32 API 绘制。\n"
                "  · 请在真正的控制台窗口里运行（Windows Terminal 最稳）\n"
                "  · 诊断：python -m n3tui --diag"
            )
        self._prev = None
        if self.render_mode == "win32":
            _cursor_visible(False)
            _legacy_paint([""])          # 清屏（Win32 填充空格，不写转义）
            return
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J\x1b[H")
        sys.stdout.flush()

    def leave(self) -> None:
        if self.snapshot or self._restored:
            return
        self._restored = True
        if self.render_mode == "win32":
            _cursor_visible(True)
            try:
                sys.stdout.write("\n")
                sys.stdout.flush()
            except (OSError, ValueError):
                pass
            return
        sys.stdout.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()

    def leave(self) -> None:
        if self.snapshot or self._restored:
            return
        self._restored = True
        sys.stdout.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()

    def paint(self, rows: list[str]) -> None:
        """整屏重绘。只写**变化的行**，否则 conhost 下会持续闪烁。

        win32 模式：Win32 字符/属性 API，完全不碰转义序列；
        vt 模式    ：光标定位 + 行级 diff 重写。
        """
        w, h = self.size()
        self.width, self.height = w, h
        lines = [_sanitize(rows[r]) if r < len(rows) else "" for r in range(h)]
        lines = [pad(line, w) for line in lines]
        prev = self._prev

        if self.snapshot:
            self._last = "".join(lines)
            self._prev = lines
            return

        if self.render_mode == "win32":
            if _win32_draw(lines, prev if prev is not None and len(prev) == h else None,
                           w, h):
                self._prev = lines
                return
            # Win32 不行就落到 _legacy_paint（纯文本、无颜色）
            if _legacy_paint([_CSI_RE.sub("", x) for x in lines]):
                self._prev = lines
                return

        self._prev = lines
        if prev is None or len(prev) != h:
            out = "\x1b[H" + "\r\n".join(lines)
        else:
            chunks = []
            for i, line in enumerate(lines):
                if line != prev[i]:
                    chunks.append(f"\x1b[{i + 1};1H" + line)
            if not chunks:
                return                      # 一个字都没变：一次写入都不做
            out = "".join(chunks)
        try:
            sys.stdout.write(out)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass

    def invalidate(self) -> None:
        """屏幕尺寸变了/被外部改过：下次整屏重画。"""
        self._prev = None

    def last_frame(self) -> str:
        return getattr(self, "_last", "")

    # -- 按键 ------------------------------------------------------------
    def read_keys(self, timeout: float = 0.05) -> list[Key]:
        if self.snapshot:
            return []
        if self._pending:                 # VT 探针期间误收到的按键
            out, self._pending = self._pending, []
            return out
        if os.name == "nt":
            return self._read_win(timeout)
        return self._read_posix(timeout)

    def _read_win(self, timeout: float) -> list[Key]:
        import msvcrt

        keys: list[Key] = []
        deadline = time.monotonic() + timeout
        while True:
            try:
                hit = msvcrt.kbhit()
            except OSError:
                # stdin 不是控制台（被重定向 / 管道）：当作没有按键，别崩。
                time.sleep(min(timeout, 0.05))
                return keys
            if hit:
                try:
                    ch = msvcrt.getwch()
                except OSError:
                    return keys
                if ch in ("\x00", "\xe0"):
                    try:
                        code = msvcrt.getwch()
                    except OSError:
                        continue
                    name = _WIN_ARROWS.get(code)
                    if name:
                        keys.append(Key(name))
                    continue
                keys.append(self._plain(ch))
                continue
            if keys or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return keys

    def _read_posix(self, timeout: float) -> list[Key]:
        import select

        keys: list[Key] = []
        if not select.select([sys.stdin], [], [], timeout)[0]:
            return keys
        data = sys.stdin.read(1)
        if data == "\x1b":
            seq = ""
            while select.select([sys.stdin], [], [], 0.01)[0]:
                seq += sys.stdin.read(1)
                if len(seq) >= 3:
                    break
            name = {"[A": _UP, "[B": _DOWN, "[C": _RIGHT, "[D": _LEFT,
                    "[5~": _PGUP, "[6~": _PGDN, "[H": _HOME, "[F": _END,
                    "[3~": _DELETE}.get(seq)
            keys.append(Key(name) if name else Key(_ESC))
            return keys
        keys.append(self._plain(data))
        return keys

    @staticmethod
    def _plain(ch: str) -> Key:
        if ch in ("\r", "\n"):
            return Key(_ENTER)
        if ch == "\x1b":
            return Key(_ESC)
        if ch == "\t":
            return Key(_TAB)
        if ch in ("\x08", "\x7f"):
            return Key(_BACKSPACE)
        if ch == "\x03":            # Ctrl-C
            return Key("ctrl_c")
        return Key("char", ch)
