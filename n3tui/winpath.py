# SPDX-License-Identifier: AGPL-3.0-or-later
"""Windows 的 PATH 辅助：读注册表里的真实 PATH，并合并进当前进程。

为什么需要：进程的 PATH 是**启动那一刻**的副本。装完 ffmpeg（或改了 PATH）之后，
已经开着的终端、桌面快捷方式起的进程、以及它们派生的子进程，看到的都还是旧 PATH。
典型症状：`where ffmpeg` 在 cmd 里能出来，但脚本里 `shutil.which("ffmpeg")` 是 None。

所以这里直接读注册表（HKCU\\Environment 与机器级 Session Manager\\Environment），
把两边拼起来给"查找"和"子进程"用。
"""
from __future__ import annotations

import os
import sys

_USER = r"Environment"
_MACHINE = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"


def _expand(value: str) -> str:
    """展开 %VAR%；进程环境里没有的变量就用系统 API 兜一层。"""
    out = os.path.expandvars(value)
    if "%" not in out:
        return out
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.ExpandEnvironmentStringsW(value, buf, 32768):
            return buf.value
    except Exception:                                          # noqa: BLE001
        pass
    return out


def _reg_path(hive, sub: str) -> str:
    try:
        import winreg
    except ImportError:
        return ""
    try:
        with winreg.OpenKey(hive, sub) as key:
            return _expand(str(winreg.QueryValueEx(key, "Path")[0]))
    except OSError:
        return ""


def registry_path_dirs() -> list[str]:
    """注册表里的 PATH 目录（机器级 + 用户级，按这个顺序）。"""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    raw = ";;".join(filter(None, (
        _reg_path(winreg.HKEY_LOCAL_MACHINE, _MACHINE),
        _reg_path(winreg.HKEY_CURRENT_USER, _USER),
    )))
    return _split(raw)


def _split(raw: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in raw.split(";"):
        p = part.strip().strip('"')
        if not p:
            continue
        key = p.lower().rstrip("\\")
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def process_path_dirs() -> list[str]:
    return _split(os.environ.get("PATH", ""))


def merged_dirs() -> list[str]:
    """进程 PATH + 注册表 PATH，去重保序（进程的在前，保证原有优先级）。"""
    out: list[str] = []
    seen: set[str] = set()
    for p in process_path_dirs() + registry_path_dirs():
        key = p.lower().rstrip("\\")
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def merged_path() -> str:
    return ";".join(merged_dirs())


def refresh_process_path() -> bool:
    """把合并后的 PATH 写回当前进程（让 which() 也能看见）。返回是否发生了变化。"""
    old = os.environ.get("PATH", "")
    new = merged_path()
    if new == old:
        return False
    os.environ["PATH"] = new
    return True


def extra_dirs() -> list[str]:
    """只在注册表里、进程 PATH 里没有的目录（用于诊断输出）。"""
    have = {p.lower().rstrip("\\") for p in process_path_dirs()}
    return [p for p in registry_path_dirs() if p.lower().rstrip("\\") not in have]
