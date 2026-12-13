"""n3env.py — 跨机器环境适配层（仓库定位 / 外部工具探测 / 控制台 / 可移植命令）

设计目标：**任何一台 Windows x64 机器、克隆到任意目录、任意用户名**，都不用改脚本。

    * 仓库根由本文件位置推导，不写死盘符与用户名；
    * ffmpeg / ffprobe / ffplay 按「显式参数 → 环境变量 → PATH → 仓库内 →
      常见安装位置」顺序探测，并逐个 `-version` 验证能否真正运行；
    * 控制台统一 UTF-8（中文输出、含中文/空格的路径不会因 cp936 报错）；
    * 自愈命令用 `sys.executable` + 绝对路径拼装，不依赖当前目录，也不依赖
      PATH 里的 `python` 是不是 64 位；
    * mod 载荷位置集中在这里解析（`third_party/` 优先，兼容旧的 `sources/`）。

环境变量（都可选）
    N3_HOST          眼镜 IP            默认 192.168.60.2
    N3_STREAM_PORT   视频端口           默认 5573
    N3_SHELL_PORT    root shell 端口    默认 4444
    N3_FFMPEG        ffmpeg 可执行文件
    N3_FFPROBE       ffprobe 可执行文件
    N3_MOD_DIR       两个 mod (.so) 所在目录

自检（无需眼镜、无需 ffmpeg）：
    python n3env.py
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)

DEFAULT_HOST = os.environ.get("N3_HOST", "192.168.60.2")
# 默认端口跟"当前推荐路线"一致：B/videoout = 5571（A/encstream 用 5573，需显式指定）
DEFAULT_STREAM_PORT = int(os.environ.get("N3_STREAM_PORT", "5571"))
DEFAULT_SHELL_PORT = int(os.environ.get("N3_SHELL_PORT", "4444"))

# 只读脚本用的固定入口（绝对路径，避免依赖 cwd）
RUN_RCE = os.path.join(TOOLS, "run_rce.py")
N3_START = os.path.join(TOOLS, "n3_start.py")
GSH = os.path.join(TOOLS, "gsh.py")

_EXE_CACHE: dict[tuple[str, str], str | None] = {}
_DECODER_CACHE: dict[tuple[str, str], bool] = {}


# ---------------------------------------------------------------- 控制台 / 解释器


def setup_console() -> None:
    """把 stdout/stderr 切成 UTF-8，避免非中文系统上打印中文抛 UnicodeEncodeError。

    被重定向到 BytesIO/StringIO 时静默跳过（有 reconfigure 才处理）。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def is_64bit() -> bool:
    return sys.maxsize > 2 ** 32


def require_64bit(prog: str = "") -> str | None:
    """不是 64 位 Python 时返回一句可直接展示的错误，否则 None。"""
    if is_64bit():
        return None
    return (
        "%s检测到 %s 是 32 位解释器：libusb0.dll(x64) 与实测结构体偏移都不匹配。"
        "请安装 64 位 Python 后重试（python.org 默认安装包即 64 位）。"
        % (prog + "：" if prog else "", sys.version.split()[0])
    )


# ---------------------------------------------------------------- 可执行文件探测


def _exe_names(name: str) -> list[str]:
    base, ext = os.path.splitext(name)
    if ext:
        return [name]
    return [name + ".exe", name] if os.name == "nt" else [name]


def _portable_dirs() -> list[str]:
    """仓库内可随仓库分发的 ffmpeg 目录（便携版常见放法）。"""
    return [
        os.path.join(TOOLS, "ffmpeg"),
        os.path.join(TOOLS, "ffmpeg", "bin"),
        os.path.join(ROOT, "third_party", "ffmpeg"),
        os.path.join(ROOT, "third_party", "ffmpeg", "bin"),
    ]


def _common_dirs() -> list[str]:
    """各机器上 ffmpeg 的常见安装目录（都只是候选，找不到就跳过）。"""
    dirs: list[str] = []
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if base:
            dirs += [os.path.join(base, "ffmpeg", "bin"),
                     os.path.join(base, "ffmpeg")]
    local = os.environ.get("LOCALAPPDATA")
    profile = os.environ.get("USERPROFILE")
    programdata = os.environ.get("ProgramData")
    if local:
        dirs += [os.path.join(local, "Programs", "ffmpeg", "bin"),
                 os.path.join(local, "Microsoft", "WinGet", "Links")]
    if profile:
        dirs.append(os.path.join(profile, "scoop", "shims"))
    if programdata:
        dirs.append(os.path.join(programdata, "chocolatey", "bin"))
    return dirs


def _winget_packages(exe: str) -> list[str]:
    """winget 安装的包在 Packages\\<id>_<ver>\\... 下，版本号会变，只能 glob。"""
    local = os.environ.get("LOCALAPPDATA")
    if not local or not os.path.isdir(local):
        return []
    pattern = os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*",
                           "**", exe)
    try:
        return sorted(glob.glob(pattern, recursive=True))[:3]
    except OSError:
        return []


def _imageio_ffmpeg(name: str) -> str | None:
    """imageio-ffmpeg 自带一份 ffmpeg 二进制（没有 PATH 安装时的兜底）。

    只对 ffmpeg 生效：该包不带 ffprobe。
    """
    if name != "ffmpeg":
        return None
    try:
        import imageio_ffmpeg  # 可选依赖，没装就是 ImportError
    except ImportError:
        return None
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - 探测路径：任何异常都当作"没有"
        return None


def _valid_exe(path: str, explicit: bool) -> bool:
    """能用 `-version` 正常退出才算找到（排除残留快捷方式/损坏安装）。"""
    try:
        r = subprocess.run([path, "-version"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def find_exe(name: str, explicit: str = "", extra: list[str] | None = None) -> str | None:
    """找可执行文件：显式 → 环境变量 → PATH → 仓库内 → 常见安装位置。

    参数 explicit 为空表示不指定；指定了但不可用则返回 None（严格模式）。
    """
    key = (name, explicit)
    if key in _EXE_CACHE:
        return _EXE_CACHE[key]

    exe_names = _exe_names(name)
    if explicit:
        cands = [os.path.expanduser(explicit)]
    else:
        cands = []
        env_var = {"ffmpeg": "N3_FFMPEG", "ffprobe": "N3_FFPROBE",
                   "ffplay": "N3_FFPLAY"}.get(name)
        if env_var:
            val = os.environ.get(env_var, "")
            if val:
                cands.append(os.path.expanduser(val))
        for n in exe_names:
            w = shutil.which(n)
            if w:
                cands.append(w)
        cands += [os.path.join(d, n) for d in _portable_dirs() for n in exe_names]
        cands += [c for c in (_imageio_ffmpeg(name),) if c]
        cands += [os.path.join(d, n) for d in _common_dirs() for n in exe_names]
        cands += _winget_packages(exe_names[0])
        if extra:
            cands += list(extra)

    seen: set[str] = set()
    for c in cands:
        c = os.path.abspath(os.path.expanduser(c)) if c else ""
        if not c or c in seen:
            continue
        seen.add(c)
        if not os.path.isfile(c):
            continue
        if _valid_exe(c, bool(explicit)):
            _EXE_CACHE[key] = c
            return c
    _EXE_CACHE[key] = None
    return None


def find_ffmpeg(explicit: str = "") -> str | None:
    return find_exe("ffmpeg", explicit)


def find_ffprobe(explicit: str = "", ffmpeg_path: str = "") -> str | None:
    """ffprobe：显式 → N3_FFPROBE → 与 ffmpeg 同目录 → PATH → 常见位置。"""
    extra: list[str] = []
    if ffmpeg_path:
        d = os.path.dirname(os.path.abspath(ffmpeg_path))
        extra += [os.path.join(d, n) for n in _exe_names("ffprobe")]
    return find_exe("ffprobe", explicit, extra=extra)


def find_ffplay(explicit: str = "") -> str | None:
    return find_exe("ffplay", explicit)


def has_decoder(ffmpeg_path: str, decoder: str) -> bool:
    """ffmpeg 是否带某个解码器（用于自动选 h264_cuvid 等硬解）。"""
    key = (ffmpeg_path, decoder)
    if key in _DECODER_CACHE:
        return _DECODER_CACHE[key]
    ok = False
    try:
        r = subprocess.run([ffmpeg_path, "-hide_banner", "-decoders"],
                           capture_output=True, timeout=20, text=True,
                           encoding="utf-8", errors="replace")
        ok = r.returncode == 0 and decoder in (r.stdout or "")
    except (OSError, subprocess.SubprocessError):
        ok = False
    _DECODER_CACHE[key] = ok
    return ok


def pick_h264_decoder(ffmpeg_path: str, mode: str = "auto") -> str:
    """选 H.264 解码器：auto 优先 cuvid（N 卡），否则软件解码（空串）。"""
    if mode in ("sw", "software", "none"):
        return ""
    if mode == "cuvid":
        if has_decoder(ffmpeg_path, "h264_cuvid"):
            return "h264_cuvid"
        print("[warn] 没装 h264_cuvid，回落到软件解码", file=sys.stderr, flush=True)
        return ""
    # auto
    if has_decoder(ffmpeg_path, "h264_cuvid"):
        return "h264_cuvid"
    return ""


# ---------------------------------------------------------------- 可移植命令拼装


def quote(p: str) -> str:
    """给 shell=True 的命令串加引号（Windows cmd 规则：含空格/中文都要加）。"""
    return '"%s"' % p


def _py(script: str) -> str:
    return "%s %s" % (quote(sys.executable), quote(script))


def default_rndis_cmd(host: str = DEFAULT_HOST) -> str:
    """RNDIS 轻量复位（设备侧 ifconfig rndis0 重开），可直接给 subprocess(shell=True)。"""
    dev_cmd = (
        "foo;ifconfig rndis0 down; sleep 1; ifconfig rndis0 up; "
        "sleep 1; ifconfig rndis0 %s netmask 255.255.255.0 up; true" % host
    )
    return '%s --cmd "%s" --send --yes' % (_py(RUN_RCE), dev_cmd)


def default_rearm_cmd(bitrate: int = 20) -> str:
    """重布防（重启 UI + 等 5573），给 vcam/relay 的断流自愈用。"""
    return "%s --arm-only --bitrate %d" % (_py(N3_START), int(bitrate))


def run_py(script: str, args: list[str] | None = None, **kw) -> subprocess.CompletedProcess:
    """用当前解释器跑同目录里的脚本（列表参数，不走 shell）。"""
    argv = [sys.executable, os.path.join(TOOLS, script)] + list(args or [])
    kw.setdefault("cwd", ROOT)
    return subprocess.run(argv, **kw)


# ---------------------------------------------------------------- mod 载荷


_MOD_RELATIVE = {
    "n3mods.so": (
        os.path.join("third_party", "e420z", "payloads", "n3mods.so"),
        os.path.join("third_party", "e420z-upstream", "app", "assets", "mods", "n3mods.so"),
        os.path.join("sources", "e420z", "DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP-main",
                     "app", "assets", "mods", "n3mods.so"),
    ),
    "n3encstream.so": (
        os.path.join("third_party", "e420z", "payloads", "n3encstream.so"),
        os.path.join("third_party", "e420z-upstream", "mods", "h264", "n3encstream.so"),
        os.path.join("sources", "e420z", "DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP-main",
                     "mods", "h264", "n3encstream.so"),
    ),
    # B 方案（兜底）：只读已编码的 app-liveview 流，不开第二个编码器
    "n3videoout.so": (
        os.path.join("third_party", "e420z", "payloads", "n3videoout.so"),
        os.path.join("third_party", "e420z-upstream", "mods", "h264", "n3videoout.so"),
    ),
}


def mod_candidates(name: str) -> list[str]:
    """某个 mod 的所有候选路径（按优先级）。"""
    cands: list[str] = []
    env_dir = os.environ.get("N3_MOD_DIR", "")
    if env_dir:
        cands.append(os.path.join(os.path.expanduser(env_dir), name))
    cands += [os.path.join(ROOT, rel) for rel in _MOD_RELATIVE.get(name, ())]
    return cands


def find_mod(name: str) -> str | None:
    for c in mod_candidates(name):
        if os.path.isfile(c):
            return c
    return None


def mod_hint(name: str) -> str:
    """找不到 mod 时给用户的下一步（列出所有查过的路径）。"""
    lines = ["  查找过的位置："] + ["    - %s" % c for c in mod_candidates(name)]
    lines.append("  修复：把 E420Z 载荷放到 %s，或用 N3_MOD_DIR 指向它们的目录"
                 % os.path.join(ROOT, "third_party", "e420z", "payloads"))
    return "\n".join(lines)


# ---------------------------------------------------------------- 自检


def selftest() -> int:
    print("n3env self-test")
    print("  ROOT   : %s" % ROOT)
    print("  TOOLS  : %s" % TOOLS)
    print("  python : %s (%s)" % (sys.version.split()[0],
                                  "64-bit" if is_64bit() else "32-bit"))
    print("  host   : %s  stream=%d shell=%d"
          % (DEFAULT_HOST, DEFAULT_STREAM_PORT, DEFAULT_SHELL_PORT))

    ff = find_ffmpeg()
    print("  ffmpeg : %s" % (ff or "(未找到；可用 N3_FFMPEG 指定)"))
    pr = find_ffprobe(ffmpeg_path=ff or "")
    print("  ffprobe: %s" % (pr or "(未找到；可用 N3_FFPROBE 指定)"))
    if ff:
        print("  cuvid  : %s" % ("可用（auto 会启用硬解）"
                                 if has_decoder(ff, "h264_cuvid") else "不可用（走软解）"))

    missing = []
    loader_ok = bool(find_mod("n3mods.so"))
    if not loader_ok:
        missing.append("n3mods.so")
    # 两条设备端路线至少要有其中一条（B 是默认；A 只在完整仓库里有）
    have_mode = [n for n in ("n3videoout.so", "n3encstream.so") if find_mod(n)]
    for name in ("n3mods.so", "n3videoout.so", "n3encstream.so"):
        p = find_mod(name)
        print("  %-14s %s" % (name + ":", p or "(缺失)"))
    if not have_mode:
        missing.append("n3videoout.so")
    if missing:
        print("  [warn] 缺少 %s，n3_start.py 无法部署（见 n3env.mod_hint）"
              % "、".join(missing))
    else:
        print("  [ok  ] 设备端路线可用：%s" % "、".join(have_mode))

    cmd = default_rearm_cmd(20)
    ok = sys.executable in cmd and quote(N3_START) in cmd
    print("  rearm  : %s" % ("OK（不依赖 cwd/PATH）" if ok else "FAIL"))
    print("  rndis  : %s" % ("OK" if quote(RUN_RCE) in default_rndis_cmd() else "FAIL"))
    print("RESULT: %s" % ("PASS" if not missing and ok else "WARN"))
    return 0 if not missing and ok else 1


if __name__ == "__main__":
    setup_console()
    sys.exit(selftest())
