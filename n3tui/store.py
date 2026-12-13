# SPDX-License-Identifier: AGPL-3.0-or-later
"""轻量状态持久化：模式/码率/前置清单/上一次运行结果。

放在项目目录下 `.state/state.json`（不进 git）。写盘用 tmp + os.replace，
断电最坏是丢一次状态，不会读出半个 JSON。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

VERSION = 1

DEFAULTS: dict = {
    "version": VERSION,
    "ctx": {"udp_port": 5000, "force": False},
    "last": {},
    "runs": 0,
}


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict = json.loads(json.dumps(DEFAULTS))
        self.load()

    # -- io --------------------------------------------------------------
    def load(self) -> None:
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for key, val in DEFAULTS.items():
            cur = data.get(key, val)
            if isinstance(val, dict) and isinstance(cur, dict):
                merged = dict(val)
                merged.update(cur)
                self.data[key] = merged
            else:
                self.data[key] = cur

    def save(self) -> None:
        """原子写：先写同目录的临时文件，再 os.replace。

        刻意不用 tempfile.mkstemp：临时文件必须和目标在**同一目录**，这样
        replace 才是原子的；而且不依赖系统临时目录的权限（有些机器/沙箱里
        系统 temp 会被拦，写在那里要么失败要么卡住）。
        """
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass

    # -- 常用访问 --------------------------------------------------------
    @property
    def ctx(self) -> dict:
        return self.data.setdefault("ctx", dict(DEFAULTS["ctx"]))

    def set_last(self, item_id: str, code: int | None, log_path: Path | None) -> None:
        self.data.setdefault("last", {})[item_id] = {
            "code": code,
            "log": str(log_path) if log_path else "",
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.data["runs"] = int(self.data.get("runs", 0)) + 1
        self.save()

    def last(self, item_id: str) -> dict:
        return self.data.setdefault("last", {}).get(item_id, {})
        self.save()
