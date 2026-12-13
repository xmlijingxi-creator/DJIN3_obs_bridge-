# SPDX-License-Identifier: AGPL-3.0-or-later
"""构建单文件 exe：`python release/build.py`

做的事：
  1. 下载/复用 embeddable Python（约 11 MB，缓存在 release/build/cache/）
  2. 组装 payload/：python + n3tui + vendor + selftest + fetch_ffmpeg + docs
  3. 写 python312._pth，让 `-m n3tui` 能从解包根目录 import
  4. 打 payload.zip
  5. 调 PyInstaller 把 launcher.py + payload.zip 打成 dist/n3-suite.exe
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent      # n3-suite/
REL = ROOT / "release"
BUILD = REL / "build"
CACHE = BUILD / "cache"
PAYLOAD = BUILD / "payload"
DIST = REL / "dist"

PY_VER = "3.12.10"
PY_URL = (f"https://www.python.org/ftp/python/{PY_VER}/"
          f"python-{PY_VER}-embed-amd64.zip")

# 要进 payload 的东西（相对仓库根）
# LICENSE / NOTICE / licenses 必带：AGPL 要求分发二进制时随附许可与署名文件
INCLUDE = ["n3tui", "vendor", "docs", "licenses",
           "selftest.py", "fetch_ffmpeg.py", "bind_driver.py",
           "LICENSE", "NOTICE", "SECURITY.md"]
SKIP_DIRS = {"__pycache__", ".git", ".state", "logs"}
# 只跳"按需下载"的便携版 ffmpeg；third_party/e420z 里的 .so 与许可证必须进包
SKIP_REL = {"third_party/ffmpeg"}
SKIP_FILES = {"flight_test.h264"}

# ---- 精简版（lite）：拆掉提权/写设备的脚本与菜单项 ----
LITE = os.environ.get("N3_LITE", "0").strip() in ("1", "true", "yes")
LITE_SCRIPTS = {
    "vendor/n3-b-mini/tools/n3_start.py",   # 部署/布防（走 RCE 写 /vendor）
    "vendor/n3-b-mini/tools/gsh.py",        # root shell（4444）
    "vendor/n3-b-mini/tools/run_rce.py",    # blackbox RCE
    "vendor/n3-b-mini/tools/opendji_duml",  # RCE 实现（exp_blackbox_rce + duml）
}
EXCLUDE: set[str] = {x.strip() for x in os.environ.get("N3_EXCLUDE", "").split(",") if x.strip()}
if LITE:
    EXCLUDE |= LITE_SCRIPTS
SUFFIX = "-lite" if LITE else ""


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def _valid_zip(path: Path) -> bool:
    """完整性校验：能打开、里面有 python.exe、且 CRC 全对。

    之前只判断"文件大于 1 MB 就复用"，结果把上次中断留下的 4 MB 半截包
    当成了完整包（官方是 ~11 MB），会解出残缺的 Python。
    """
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if "python.exe" not in names:
                return False
            return zf.testzip() is None
    except (OSError, zipfile.BadZipFile):
        return False


def fetch_python() -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    zip_path = CACHE / Path(PY_URL).name
    if zip_path.is_file() and _valid_zip(zip_path):
        log(f"复用已缓存的解释器：{zip_path.name}（{zip_path.stat().st_size / 1048576:.1f} MB）")
        return zip_path
    if zip_path.is_file():
        log(f"缓存不可用（{zip_path.stat().st_size / 1048576:.1f} MB，疑似不完整），重新下载")
        zip_path.unlink()
    part = zip_path.with_suffix(".part")
    log(f"下载 {PY_URL}（这条线路可能只有几十 KB/s，耐心等）")
    req = urllib.request.Request(PY_URL, headers={"User-Agent": "n3-suite-build"})
    total = 0
    last_note = 0.0
    with urllib.request.urlopen(req, timeout=180) as r, open(part, "wb") as fh:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            total += len(chunk)
            if total / 1048576 - last_note >= 1:
                last_note = total / 1048576
                log(f"  … {total / 1048576:.1f} MB")
    part.replace(zip_path)
    log(f"下载完成：{total / 1048576:.1f} MB")
    if not _valid_zip(zip_path):
        raise SystemExit("[x] 下载下来的 zip 校验失败")
    return zip_path


def copy_tree(src: Path, dst: Path) -> None:
    try:
        base = src.relative_to(ROOT)
    except ValueError:
        base = Path()
    for cur, dirs, files in os.walk(src):
        rel = Path(cur).relative_to(src)
        keep = []
        for d in dirs:
            if d in SKIP_DIRS:
                continue
            if (rel / d).as_posix() in SKIP_REL:
                continue
            if (base / rel / d).as_posix() in EXCLUDE:
                continue
            keep.append(d)
        dirs[:] = keep
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for name in files:
            if name in SKIP_FILES or name.endswith((".pyc", ".h264", ".mp4")):
                continue
            if (base / rel / name).as_posix() in EXCLUDE:
                continue
            shutil.copy2(Path(cur) / name, dst / rel / name)


def main() -> int:
    shutil.rmtree(PAYLOAD, ignore_errors=True)
    PAYLOAD.mkdir(parents=True)
    DIST.mkdir(parents=True, exist_ok=True)
    # 只清本变体（完整版/精简版）的产物，别把另一个 zip 删掉
    shutil.rmtree(DIST / ("portable" + SUFFIX), ignore_errors=True)

    py_zip = fetch_python()
    log("解包 embeddable Python")
    with zipfile.ZipFile(py_zip) as zf:
        zf.extractall(PAYLOAD / "python")

    # 让 -m n3tui 能在解包根目录工作：._pth 里加上 ..
    pth = PAYLOAD / "python" / "python312._pth"
    pth.write_text("python312.zip\n.\n..\n", encoding="utf-8")
    log(f"写入 {pth.name}: {pth.read_text().strip().splitlines()}")

    for name in INCLUDE:
        src = ROOT / name
        if src.is_dir():
            copy_tree(src, PAYLOAD / name)
            log(f"打包目录 {name}/")
        elif src.is_file():
            shutil.copy2(src, PAYLOAD / name)
            log(f"打包文件 {name}")

    if LITE:
        (PAYLOAD / "LITE").write_text("lite\n", encoding="utf-8")
        log("payload 里写入 LITE 标记")

    zip_out = BUILD / "payload.zip"
    log("压缩 payload.zip …")
    with zipfile.ZipFile(zip_out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for cur, _dirs, files in os.walk(PAYLOAD):
            for name in files:
                full = Path(cur) / name
                zf.write(full, full.relative_to(PAYLOAD).as_posix())
    log(f"payload.zip = {zip_out.stat().st_size / 1048576:.1f} MB")

    # ---- 正式产物：onedir（不依赖 %TEMP%，中文路径/用户名都能跑）----
    # 单文件的启动器要先把自己解包到临时目录，这一步失败时我们的代码根本没机会跑
    #（"Could not create temporary directory!"）。onedir 直接用解压好的目录，绕开。
    log("PyInstaller (onedir) …")
    cmd2 = [sys.executable, "-m", "PyInstaller",
            "--noconfirm", "--clean", "--onedir", "--console",
            "--name", "n3-suite",
            "--add-data", f"{zip_out}{os.pathsep}.",
            "--distpath", str(DIST / ("portable" + SUFFIX)),
            "--workpath", str(BUILD / "pyi-dir"),
            "--specpath", str(BUILD / "spec-dir"),
            str(REL / "launcher.py")]
    r2 = subprocess.run(cmd2, cwd=str(ROOT))
    if r2.returncode != 0:
        log(f"PyInstaller(onedir) 失败 rc={r2.returncode}")
        return r2.returncode

    port_dir = DIST / ("portable" + SUFFIX) / "n3-suite"
    if not port_dir.is_dir():
        log("没产出 onedir 目录")
        return 1
    # portable 目录里的启动脚本：直接拉起同目录的 exe（不需要系统 Python）
    (port_dir / "启动.bat").write_text(
        "@echo off\r\n"
        "rem KEEP THIS FILE PURE ASCII (see run.bat for why).\r\n"
        "setlocal\r\n"
        "cd /d \"%~dp0\"\r\n"
        "set \"LAUNCHED=\"\r\n"
        "echo %cmdcmdline% | find /i \"%~nx0\" >nul && set \"LAUNCHED=1\"\r\n"
        "n3-suite.exe %*\r\n"
        "set \"RC=%ERRORLEVEL%\"\r\n"
        "if defined LAUNCHED if \"%~1\"==\"\" pause\r\n"
        "exit /b %RC%\r\n",
        encoding="ascii")

    # 许可与署名文件必须**看得见**地放在 zip 顶层（AGPL/LGPL 都要求随二进制提供）
    for rel in ("LICENSE", "NOTICE", "SECURITY.md"):
        src = ROOT / rel
        if src.is_file():
            shutil.copy2(src, port_dir / rel)
    if (ROOT / "licenses").is_dir():
        shutil.copytree(ROOT / "licenses", port_dir / "licenses", dirs_exist_ok=True)
    if LITE:
        (port_dir / "LITE").write_text("lite\n", encoding="utf-8")
        log("精简版：已写入 LITE 标记，菜单去掉提权/写设备项")
    log(f"onedir：{port_dir}（含 LICENSE / NOTICE / licenses）")

    zpath = DIST / ("n3-suite" + SUFFIX + "-portable.zip")
    log("打包 portable zip …")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for cur, _dirs, files in os.walk(port_dir):
            for name in files:
                full = Path(cur) / name
                zf.write(full, (Path("n3-suite") / full.relative_to(port_dir)).as_posix())
    log(f"zip：{zpath}（{zpath.stat().st_size / 1048576:.1f} MB）")

    # ---- 可选：单文件 exe（N3_ONEFILE=1）----
    if os.environ.get("N3_ONEFILE", "0").strip() == "1":
        boot_dir = os.environ.get("N3_BOOT_TMPDIR", "").strip()
        cmd = [sys.executable, "-m", "PyInstaller",
               "--noconfirm", "--clean", "--onefile", "--console",
               "--name", "n3-suite"]
        if boot_dir:
            cmd += ["--runtime-tmpdir", boot_dir]
        cmd += ["--add-data", f"{zip_out}{os.pathsep}.",
                "--distpath", str(DIST),
                "--workpath", str(BUILD / "pyi"),
                "--specpath", str(BUILD),
                str(REL / "launcher.py")]
        log(f"PyInstaller (onefile) … runtime-tmpdir={boot_dir or '(系统 TEMP)'}")
        r = subprocess.run(cmd, cwd=str(ROOT))
        exe = DIST / "n3-suite.exe"
        if r.returncode != 0 or not exe.is_file():
            log(f"单文件构建失败 rc={r.returncode}（正式产物不受影响）")
        else:
            log(f"exe：{exe}（{exe.stat().st_size / 1048576:.1f} MB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
