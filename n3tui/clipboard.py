# SPDX-License-Identifier: AGPL-3.0-or-later
"""剪贴板：把 OBS 地址复制出去。

顺序：PowerShell `Set-Clipboard`（UTF-8 stdin，中文/特殊字符安全）
     -> `clip.exe`（老系统兜底，走代码页）
     -> 失败时由调用方把地址显示出来让用户手抄。
"""
from __future__ import annotations

import os
import subprocess

_PS = ("$t=[Console]::In.ReadToEnd(); "
       "Set-Clipboard -Value $t; "
       "Write-Output ('ok:' + $t.Length)")


def copy(text: str) -> tuple[bool, str]:
    if os.name != "nt":
        return _copy_posix(text)

    for cmd, name in (
        (["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS], "powershell"),
        (["clip"], "clip.exe"),
    ):
        try:
            proc = subprocess.run(
                cmd,
                input=text,
                text=True,
                encoding="utf-8" if name == "powershell" else "mbcs",
                errors="replace",
                capture_output=True,
                timeout=8,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            return True, name
    return False, ""


def _copy_posix(text: str) -> tuple[bool, str]:
    for cmd, name in ((["xclip", "-selection", "clipboard"], "xclip"),
                      (["pbcopy"], "pbcopy"),
                      (["wl-copy"], "wl-copy")):
        try:
            proc = subprocess.run(cmd, input=text, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            return True, name
    return False, ""
