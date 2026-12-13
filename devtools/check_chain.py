# SPDX-License-Identifier: AGPL-3.0-or-later
"""端到端只读验证：走 TUI 的真实执行通道跑一次 n3_start.py --check。

--check 是只读的：不改设备、不 remount、不 setprop、不主动起 4444
（4444 已经开着时它只读状态）。用来证明
「TUI -> runner（子进程/流式/日志） -> n3-b-mini -> 真设备」这条链是通的。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:          # 直接 `python devtools\\x.py` 时也能 import
    sys.path.insert(0, str(ROOT))

from n3tui import content, probe, runner  # noqa: E402

tools, _ = probe.find_tools("")
if tools is None:
    sys.exit("找不到 tools")

item = content.ITEMS_BY_ID["plan"]
ctx = content.Ctx()
argv = item.argv(ctx)
print(f"cmd: python {' '.join(argv)}")
print(f"cwd: {tools}")

job = runner.start(item.id, item.title, argv[0], argv[1:], tools, Path("logs"))
t0 = time.monotonic()
first = None
seen = 0
while not job.done and time.monotonic() - t0 < 120:
    chunk, cursor = job.since(seen)
    if chunk:
        if first is None:
            first = time.monotonic() - t0
        for line in chunk:
            print(f"{time.monotonic() - t0:6.2f}s | {line}")
        seen = cursor
    time.sleep(0.05)

print(f"--- done={job.done} exit={job.exit_code} "
      f"first_line_at={first}s total={time.monotonic() - t0:.1f}s")
print(f"--- log={job.log_path}")
