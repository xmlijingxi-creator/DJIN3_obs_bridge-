#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""把已安装的 libusb-win32 驱动包重新应用到眼镜的 MI_03~MI_07。

用法：
    python bind_driver.py             # 需要管理员（会弹 UAC）
    python bind_driver.py --dry-run   # 只打印将执行的命令

前提：这台机器**已经装过**该驱动包（%SystemRoot%\\INF 里有覆盖
USB\\VID_2CA3&PID_0020&MI_0x 的 oem*.inf）。全新机器上没有任何驱动包时，
这一步只能先用 Zadig 手动装一次——程序不会静默安装内核驱动。

TUI 的「环境准备」屏按 B 调用的就是它（跑在后台任务里，输出进面板）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from n3tui.envcheck import bind_driver  # noqa: E402

if __name__ == "__main__":
    sys.exit(bind_driver(dry_run="--dry-run" in sys.argv[1:]))
