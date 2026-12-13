# SPDX-License-Identifier: AGPL-3.0-or-later
"""执行层：把 n3-b-mini 的脚本当子进程跑，流式收输出、可取消、落日志。

为什么用子进程而不是 import 进来调用：
* 这些脚本本来就有完整的 CLI、退出码和自愈语义，重复实现只会漂移；
* 它们会自己 reconfigure 控制台 / 起线程 / kill 进程，在同一进程里跑会互相污染；
* 取消（Ctrl 级停止）只需要 terminate 一个进程树，干净。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

MAX_LINES = 4000


@dataclass
class Job:
    item_id: str
    label: str
    argv: list[str]
    cwd: Path | None
    log_path: Path | None = None
    started: float = field(default_factory=time.monotonic)
    exit_code: int | None = None
    done: bool = False
    killed: bool = False
    dry: bool = False
    lines: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _seen: int = 0
    proc: subprocess.Popen | None = None

    # -- 输出 ------------------------------------------------------------
    def append(self, line: str) -> None:
        with self._lock:
            self.lines.append(line)
            if len(self.lines) > MAX_LINES:
                del self.lines[: len(self.lines) - MAX_LINES]

    def since(self, cursor: int) -> tuple[list[str], int]:
        """取 cursor 之后的新行，返回 (新行, 新 cursor)。"""
        with self._lock:
            total = len(self.lines)
            if cursor > total:          # 被 MAX_LINES 截断过
                cursor = total
            chunk = self.lines[cursor:total]
            return chunk, total

    def text(self, limit: int = 600) -> list[str]:
        with self._lock:
            return list(self.lines[-limit:])

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    @property
    def running(self) -> bool:
        return not self.done


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 这些脚本自己会做 UTF-8 控制台处理；这里再兜一层，避免子进程在管道里炸编码。
    env.setdefault("PYTHONUTF8", "1")
    # 关键：把注册表里的真实 PATH 合并进来。否则"装完 ffmpeg 但没重开终端"时，
    # 子进程（n3env / n3_relay）也看不到 ffmpeg，中继会以退出码 4 失败。
    try:
        from . import winpath

        merged = winpath.merged_path()
        if merged:
            env["PATH"] = merged
    except Exception:                                          # noqa: BLE001
        pass
    return env


def _header(job: Job, python: str) -> list[str]:
    return [
        "# n3-tui run",
        f"# time  : {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"# cwd   : {job.cwd}",
        f"# cmd   : {python} " + " ".join(job.argv),
        "#" + "-" * 68,
    ]


def start(item_id: str, label: str, script: str, args: list[str],
          tools_dir: Path | None, log_dir: Path | None,
          dry: bool = False) -> Job:
    """启动一个任务。dry=True 时不真的执行，只回放一段示例输出。"""
    argv = [script] + list(args)
    job = Job(item_id=item_id, label=label, argv=argv, cwd=tools_dir, dry=dry)

    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            job.log_path = log_dir / f"{stamp}-{item_id}.log"
        except OSError:
            job.log_path = None

    # 只有显式 dry（或既没 cwd 又给的是相对脚本名）才走演练；
    # 绝对路径脚本（如 TUI 自己的 selftest.py）即使没有 tools 目录也能真跑。
    if dry or (tools_dir is None and not Path(script).is_absolute()):
        _run_dry(job)
        return job

    python = sys.executable
    # script 可以是 tools 目录里的相对名，也可以是绝对路径（比如 TUI 自己的 selftest.py）
    target = script if Path(script).is_absolute() else str(Path(tools_dir) / script)
    cwd = Path(tools_dir) if tools_dir is not None else Path(target).parent
    full = [python, "-u", target] + list(args)
    try:
        job.proc = subprocess.Popen(
            full,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=_child_env(),
        )
    except OSError as exc:
        job.append(f"[tui] 无法启动 {script}：{exc}")
        job.exit_code = -1
        job.done = True
        return job

    threading.Thread(target=_pump, args=(job,), name=f"job-{item_id}", daemon=True).start()
    return job


def _pump(job: Job) -> None:
    proc = job.proc
    assert proc is not None and proc.stdout is not None
    fh = None
    if job.log_path is not None:
        try:
            fh = open(job.log_path, "w", encoding="utf-8", errors="replace", buffering=1)
            for line in _header(job, sys.executable):
                fh.write(line + "\n")
        except OSError:
            fh = None
    try:
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            job.append(line)
            if fh is not None:
                try:
                    fh.write(line + "\n")
                except OSError:
                    fh = None
    except Exception as exc:                                   # noqa: BLE001
        job.append(f"[tui] 读取输出异常：{exc}")
    code = proc.wait()
    job.exit_code = code
    job.done = True
    tail = (f"# exit={code} elapsed={job.elapsed:.1f}s"
            + (" (stopped by user)" if job.killed else ""))
    job.append(tail)
    if fh is not None:
        try:
            fh.write(tail + "\n")
            fh.close()
        except OSError:
            pass


def cancel(job: Job, timeout: float = 4.0) -> None:
    job.killed = True
    proc = job.proc
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=timeout)
    except Exception:                                          # noqa: BLE001
        try:
            proc.kill()
        except Exception:                                      # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# dry-run：没有设备 / 只想看界面时用
# ---------------------------------------------------------------------------

_DRY: dict[str, list[str]] = {
    "env": [
        "n3env self-test",
        "  ROOT   : C:\\...\\n3-b-mini",
        "  TOOLS  : C:\\...\\n3-b-mini\\tools",
        "  python : 3.12.10 (64-bit)",
        "  host   : 192.168.60.2  stream=5571 shell=4444",
        "  ffmpeg : (未找到；可用 N3_FFMPEG 指定)",
        "  ffprobe: (未找到；可用 N3_FFPROBE 指定)",
        "  n3mods.so     : ...\\third_party\\e420z\\payloads\\n3mods.so",
        "  n3videoout.so : ...\\third_party\\e420z\\payloads\\n3videoout.so",
        "  rearm  : OK（不依赖 cwd/PATH）",
        "  rndis  : OK",
        "RESULT: WARN",
    ],
    "doctor": [
        "[ OK ] python: 3.12.10 64-bit",
        "[ OK ] libusb0.dll: ...\\tools\\libusb0.dll",
        "[ OK ] layout: descriptor offsets verified",
        "[ OK ] claim MI3/MI4/MI5/MI6/MI7",
        "[ OK ] MI4 = DUML (bulk 0x04 / 0x85)",
        "[WARN] ffmpeg: 未找到（relay/录制不可用）",
        "SUMMARY: 12 OK / 1 WARN / 0 FAIL  [dry-run 样例]",
    ],
    "plan": [
        "n3_start.py — 只读体检（--check）",
        "[step 1/9] 设备枚举（libusb0 找 2ca3:0020）",
        "[ ok ] libusb0 枚举到 1 个 2ca3:0020 节点（MI_04 = DUML）",
        "[step 2/9] RNDIS 网络 / 192.168.60.2:4444",
        "[ ok ] 192.168.60.2 网络层可达",
        "[step 8/9] 布防状态（marker / 5571）",
        "[warn] 5571 未监听 → 运行时会布防",
        "[step 9/9] 体检结论 / 执行计划",
        "  将执行：布防（app-liveview 产流 + touch videoout_on）",
    ],
    "start": [
        "n3_start.py — DJI Goggles N3 一键启动",
        "[step 1/9] 设备枚举（libusb0 找 2ca3:0020）",
        "[ ok ] libusb0 枚举到 1 个 2ca3:0020 节点（MI_04 = DUML）",
        "[step 2/9] RNDIS 网络",
        "[ ok ] 192.168.60.2 可达，4444 shell 已在监听",
        "[step 3/9] root shell（192.168.60.2:4444）",
        "[ ok ] 4444 root shell 已在（复用现有 nc 监听）",
        "[step 5/9] 传 mod（md5 相同 → 跳过）",
        "[step 6/9] 部署到 /vendor（已是最新 → 跳过）",
        "[step 7/9] 重启 UI 加载 mod",
        "[ ok ] UI 已启动（pid 1234，单实例）",
        "[ ok ] n3mods.log 出现 loaded /vendor/n3videoout.so",
        "[step 8/9] 布防 videoout（marker → 等 5571 监听）",
        "[ ok ] app-liveview 在产流（42 条统计日志）",
        "[ ok ] 5571 已监听",
        "[step 9/9] 收尾",
        "[ ok ] TCP 5571 在监听：[dry-run 样例]",
    ],
    "relay": [
        "[relay] 输出：udp://127.0.0.1:5000?pkt_size=1316（OBS 媒体源填这个地址）",
        "[relay] 已连上设备 192.168.60.2:5571",
        "[relay] in   14.8 Mbps  connects:1 rearms:0 rtsp-restarts:0",
        "[relay] in   15.1 Mbps  connects:1 rearms:0 rtsp-restarts:0",
        "[dry-run] 真实运行时会一直跑，直到按 X 停止",
    ],
}


def _run_dry(job: Job) -> None:
    """同步把示例输出塞进 job，然后标记完成。"""
    lines = _DRY.get(job.item_id, [f"[dry-run] 将执行：{job.argv[0]} " + " ".join(job.argv[1:])])
    if job.log_path is not None:
        try:
            job.log_path.parent.mkdir(parents=True, exist_ok=True)
            job.log_path.write_text(
                "\n".join(_header(job, sys.executable) + lines + ["# exit=0 (dry-run)"]),
                encoding="utf-8")
        except OSError:
            job.log_path = None
    for line in lines:
        job.append(line)
    job.exit_code = 0
    job.done = True
    job.append("# exit=0 elapsed=0.0s (dry-run)")
