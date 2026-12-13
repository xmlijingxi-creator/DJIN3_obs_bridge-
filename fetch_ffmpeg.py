#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""获取 ffmpeg（winget 优先，失败则下便携版）。

用法：
    python fetch_ffmpeg.py             # 真的装/下载
    python fetch_ffmpeg.py --dry-run   # 只解析下载地址，不下载

TUI 里的「环境准备」屏按 F 调用的就是它（跑在后台任务里，输出进面板）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from n3tui.envcheck import main_fetch  # noqa: E402

if __name__ == "__main__":
    sys.exit(main_fetch())
