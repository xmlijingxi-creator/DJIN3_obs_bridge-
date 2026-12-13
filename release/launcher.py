# SPDX-License-Identifier: AGPL-3.0-or-later
"""n3-suite 启动器（会被 PyInstaller 打成单文件 exe）。

为什么不是"直接把 TUI 冻进去"：TUI 是用 subprocess 调 vendor 里的 .py 脚本的，
冻结后 sys.executable 会指向 exe 自己，subprocess 就全废了。
所以这里的做法是：

    exe = 外壳 + payload.zip（embeddable Python + n3tui + vendor + selftest）
    首次运行：解包到 %LOCALAPPDATA%\\n3-suite\\<版本>\\
    之后：用解包里那份 python.exe 跑 `-m n3tui`，参数原样透传

好处：
  * 单文件分发，机器上不需要装 Python；
  * 解包目录是持久的，.state/ 与 logs/ 落在那里，升级换版本号即可；
  * 子进程的 sys.executable 是真正的 python.exe，runner 不用改一行。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

VERSION = "0.1.0"
APP_NAME = "n3-suite"


def _candidates() -> list[Path]:
    """解包目录候选，按"最适合便携"到"最兜底"排序。

    放在 exe 旁边的 data/ 最舒服（拷走整个文件夹就连状态一起带走）；
    但 exe 可能被放在 Program Files 之类不可写的地方，所以后面还有两级兜底。
    """
    out: list[Path] = []
    env = os.environ.get("N3_SUITE_HOME")
    if env:
        out.append(Path(env) / VERSION)
    if getattr(sys, "frozen", False):
        out.append(Path(sys.executable).resolve().parent / "data" / VERSION)
    else:
        out.append(Path(__file__).resolve().parent / "build" / "payload")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / APP_NAME / VERSION)
    out.append(Path(os.environ.get("TEMP") or ".") / APP_NAME / VERSION)
    return out


def _usable(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".write-test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _base_dir() -> Path:
    for cand in _candidates():
        if cand.is_dir() and (cand / ".payload-ok").is_file():
            return cand
    for cand in _candidates():
        if _usable(cand):
            return cand
    raise SystemExit("[x] 找不到可写的解包目录（试过：%s）"
                     % ", ".join(str(c) for c in _candidates()))


def _payload_zip() -> Path:
    # PyInstaller onefile 把 --add-data 放在 sys._MEIPASS
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "payload.zip"
    return Path(__file__).resolve().parent / "build" / "payload.zip"


def _extract(dest: Path, stamp: str = "") -> None:
    src = _payload_zip()
    if not src.is_file():
        raise SystemExit(f"[x] 找不到 payload.zip：{src}")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        print(f"[n3-suite] 解包到 {dest} …", flush=True)
        with zipfile.ZipFile(src) as zf:
            zf.extractall(tmp)
        (tmp / ".payload-ok").write_text(stamp or VERSION, encoding="utf-8")
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
    except OSError as exc:
        raise SystemExit(
            f"[x] 解包失败：{exc}\n"
            f"    目标目录：{dest}\n"
            "    常见原因：该目录只读（Program Files）、被占用（另一个实例还在跑）、\n"
            "    或被杀软拦截。把 exe 放到可写目录再试，或设置 N3_SUITE_HOME 指到可写路径。")


def _fail(msg: str) -> int:
    """启动失败时：写日志 + 双击场景停住窗口，别一闪而过。"""
    print(msg, file=sys.stderr, flush=True)
    try:
        log = Path(os.environ.get("TEMP") or ".") / "n3-suite-launcher-error.log"
        log.write_text(msg, encoding="utf-8")
        print(f"[n3-suite] 已写入 {log}", file=sys.stderr, flush=True)
    except OSError:
        pass
    if len(sys.argv) <= 1 and sys.stdin and sys.stdin.isatty():
        try:
            input("按回车关闭…")
        except (EOFError, KeyboardInterrupt):
            pass
    return 5


REQUIRED = ("python/python.exe", "n3tui/__main__.py", "n3tui/app.py",
            "vendor/n3-b-mini/tools/n3env.py")


def _payload_stamp() -> str:
    """用 payload.zip 的大小+修改时间做指纹。

    只比版本号是不够的：同一个 0.1.0 反复重建时，旧的解包目录会被当成有效，
    结果跑的还是上一版代码（这正是"重新打包后 exe 行为没变"的原因）。
    """
    src = _payload_zip()
    try:
        st = src.stat()
        return f"{VERSION}:{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return f"{VERSION}:0:0"


def _intact(dest: Path, stamp: str) -> bool:
    try:
        if (dest / ".payload-ok").read_text(encoding="utf-8").strip() != stamp:
            return False
    except OSError:
        return False
    return all((dest / rel).is_file() for rel in REQUIRED)


def ensure_payload() -> Path:
    stamp = _payload_stamp()
    for cand in _candidates():
        if _intact(cand, stamp):
            return cand
    dest = _base_dir()
    _extract(dest, stamp)
    return dest


def main() -> int:
    try:
        dest = ensure_payload()
    except SystemExit as exc:                 # _extract 里已经写好说明
        return _fail(str(exc))
    except Exception as exc:                  # noqa: BLE001
        return _fail(f"[x] 启动失败：{type(exc).__name__}: {exc}")
    py = dest / "python" / "python.exe"
    if not py.is_file():
        return _fail(f"[x] 解包后找不到解释器：{py}")
    args = [str(py), "-m", "n3tui", *sys.argv[1:]]
    try:
        return subprocess.call(args, cwd=str(dest))
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        return _fail(f"[x] 无法启动解释器：{exc}")


if __name__ == "__main__":
    sys.exit(main())
