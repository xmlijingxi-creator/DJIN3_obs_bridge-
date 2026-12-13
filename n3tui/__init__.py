# SPDX-License-Identifier: AGPL-3.0-or-later
"""n3-tui —— 把 n3-b-mini/tools 的那几个脚本收进一个终端界面。

设计原则：**只调用，不改写**。所有设备操作仍然由 n3-b-mini 里那批脚本完成，
本包负责三件事：按正确顺序把它们调起来、把每一步"为什么这么做"讲清楚、
最后把 OBS 能直接用的地址摆到屏幕上。
"""

__version__ = "0.1.0"
__all__ = ["__version__"]
