# SPDX-License-Identifier: AGPL-3.0-or-later
"""入口：`python -m n3tui`。

除了真正的 TUI，还提供三种"可测试/可交付"的模式：

    --probe            只做只读探测，打印 JSON（CI / 排障用）
    --snapshot DIR     把每个屏幕离屏渲染成文本（无 TTY 也能验证排版）
    --script FILE      用一段按键脚本驱动界面（回归测试，不碰硬件）

这三种模式都不会启动设备操作（--script 只在 --dry-run 下安全；不加 --dry-run
时它和你手按是一样的，别拿它跑真设备）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, content, probe as probe_mod, store as store_mod, ui
from .app import App

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE = ROOT / ".state" / "state.json"
DEFAULT_LOGS = ROOT / "logs"


def _parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = text.lower().split("x")
        return max(60, int(w)), max(20, int(h))
    except (ValueError, AttributeError):
        raise argparse.ArgumentTypeError("尺寸格式应为 120x36")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="n3-tui",
        description="DJI Goggles N3 -> OBS 的统一终端界面（基于 n3-b-mini/tools）",
        epilog="例：python -m n3tui            # 正常使用\n"
               "    python -m n3tui --dry-run    # 没有设备，只想看界面和流程",
    )
    ap.add_argument("--version", action="version", version=f"n3-tui {__version__}")
    ap.add_argument("--tools", default="", help="n3-b-mini/tools 的路径（默认自动找）")
    ap.add_argument("--udp-port", type=int, help="本地 UDP 端口（默认 5000）")
    ap.add_argument("--dry-run", action="store_true", help="只演练：不真的跑设备脚本")
    ap.add_argument("--mono", action="store_true", help="关掉颜色（某些终端配色下更好读）")
    ap.add_argument("--diag", action="store_true",
                    help="打印控制台诊断（渲染模式/尺寸/代码页/字体），不动设备")
    ap.add_argument("--vt", action="store_true",
                    help="强制用 ANSI/VT 渲染（默认在 Windows 上走 Win32 直绘）")
    ap.add_argument("--force-legacy", action="store_true",
                    help="[兼容保留] 现在 Windows 上默认就是 Win32 直绘")
    ap.add_argument("--probe", action="store_true", help="只读探测并打印 JSON")
    ap.add_argument("--snapshot", metavar="DIR", help="把各屏幕渲染成文本后退出")
    ap.add_argument("--script", metavar="FILE", help="按键脚本（回归测试）")
    ap.add_argument("--size", type=_parse_size, default=(120, 36),
                    help="离屏渲染尺寸，默认 120x36")
    ap.add_argument("--state", default=str(DEFAULT_STATE), help="状态文件路径")
    ap.add_argument("--log-dir", default=str(DEFAULT_LOGS), help="任务日志目录")
    # 供 UAC 提权后的子进程使用（不要手敲，除非你知道自己在干什么）
    ap.add_argument("--fix-net", action="store_true",
                    help="诊断并配置 RNDIS 网卡 192.168.60.1/24（会弹 UAC）")
    ap.add_argument("--set-ip", metavar="网卡名",
                    help="[内部] 给指定网卡配 192.168.60.1/24（需管理员）")
    ap.add_argument("--clear-ip", metavar="网卡名",
                    help="[内部] 把指定网卡改回 DHCP（需管理员）")
    ap.add_argument("--bind-driver", action="store_true",
                    help="把已安装的 libusb-win32 驱动包重新应用到 MI_03~MI_07（会弹 UAC）")
    return ap


def make_app(args, console: ui.Console) -> App:
    tools, _tried = probe_mod.find_tools(args.tools)
    p = probe_mod.probe(tools, deep=True)
    state_path = Path(args.state)
    if args.snapshot or args.script:
        # 离屏/脚本模式用独立的状态文件：不能污染用户真实的清单与"上次结果"，
        # 也让预览/回归跑出来的画面是确定的。
        state_path = ROOT / ".state" / "_offscreen.json"
        try:
            state_path.unlink()
        except OSError:
            pass
    st = store_mod.Store(state_path)
    if args.udp_port is not None:
        st.ctx["udp_port"] = args.udp_port
    st.save()
    return App(console, p, st, p.tools_dir or tools,
               Path(args.log_dir), dry=args.dry_run)


# ---------------------------------------------------------------------------
# 三种离线模式
# ---------------------------------------------------------------------------


def mode_probe(args) -> int:
    tools, tried = probe_mod.find_tools(args.tools)
    p = probe_mod.probe(tools, deep=True)
    data = probe_mod.as_dict(p)
    data["tools_tried"] = tried[:6]
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0 if p.ok else 1


def _write_frames(directory: Path, frames: dict[str, list[str]]) -> list[Path]:
    """每个屏写一份 `.txt`（去色）。

    刻意不再写 `.ansi.txt`：那些文件里是原始转义序列，用记事本打开就是
    "[1;97m n3-tui … [0m" 这种没人能读的内容，很容易被误认为"界面乱了"。
    """
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, rows in frames.items():
        plain = "\n".join(ui._CSI_RE.sub("", row) for row in rows) + "\n"
        path = directory / f"{name}.txt"
        path.write_text(plain, encoding="utf-8")
        written.append(path)
    return written


def mode_snapshot(args) -> int:
    # 离屏渲染必须永远 dry：忘了加 --dry-run 也只能演练，绝不碰真设备。
    args.dry_run = True
    console = ui.Console(snapshot_size=args.size, snapshot=True)
    app = make_app(args, console)
    frames: dict[str, list[str]] = {}

    # 1) 干净的主界面
    frames["01-main"] = app.render()

    # 2) 选中"起中继"（右侧引导换成中继那一段）
    app.select_item("relay")
    frames["02-main-relay"] = app.render()

    # 3) 跑完一次 dry 的一键布防（走真实的 job/收尾路径）
    app.select_item("start")
    app.activate(app.item())
    app.tick()
    frames["03-main-after-start"] = app.render()

    # 4) OBS 地址页
    app.jump("obs")
    frames["04-obs"] = app.render()

    # 5) 教学速查
    app.jump("teach")
    frames["05-teach"] = app.render()

    # 6) 选中"配置网卡 IP"（急救组的本地动作）
    app.jump("main")
    app.select_item("netfix")
    frames["06-main-netfix"] = app.render()

    # 7) root 命令台
    app.jump("shell")
    app.shell_lines += ["$ id", "uid=0(root) gid=0(root) groups=0(root) context=u:r:dji_services:s0"]
    frames["07-shell"] = app.render()

    # 8) 终端太小的兜底
    small = ui.Console(snapshot_size=(60, 16), snapshot=True)
    app2 = make_app(args, small)
    frames["08-tiny"] = app2.render()

    written = _write_frames(Path(args.snapshot), frames)
    for path in written:
        print(path)
    return 0


def mode_script(args) -> int:
    console = ui.Console(snapshot_size=args.size, snapshot=True)
    app = make_app(args, console)
    tokens: list[str] = []
    try:
        for line in Path(args.script).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            tokens += line.split()
    except OSError as exc:
        print(f"读不到脚本：{exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.snapshot) if args.snapshot else ROOT / "docs" / "frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    frames: dict[str, list[str]] = {}
    for i, token in enumerate(tokens):
        key = _token_key(token)
        if key is None:
            print(f"忽略未知按键：{token}", file=sys.stderr)
            continue
        app.handle(key)
        app.tick()
        frames[f"frame-{i:03d}-{token.replace(':', '-')}"] = app.render()
        if app.quit:
            break
    _write_frames(out_dir, frames)
    print(f"跑完 {len(frames)} 帧 -> {out_dir}")
    return 0


def _token_key(token: str) -> ui.Key | None:
    table = {"up": ui.UP, "down": ui.DOWN, "left": ui.LEFT, "right": ui.RIGHT,
             "pgup": ui.PGUP, "pgdn": ui.PGDN, "home": ui.HOME, "end": ui.END,
             "enter": ui.ENTER, "esc": ui.ESC, "tab": ui.TAB,
             "backspace": ui.BACKSPACE, "delete": ui.DELETE, "ctrl-c": "ctrl_c"}
    if token.startswith("char:"):
        return ui.Key("char", token[5:])
    name = table.get(token)
    if name is None and len(token) == 1:
        return ui.Key("char", token)
    return ui.Key(name) if name else None


# ---------------------------------------------------------------------------


def mode_fix_net(dry: bool = False) -> int:
    """命令行版的『配置网卡 IP』：诊断 + 必要时提权配置 + 复核。"""
    from . import netcfg

    print("RNDIS 诊断")
    print("-" * 52)
    src = netcfg.route_source()
    ready = netcfg.link_ready()
    print(f"  到 192.168.60.2 的源地址   {src or '无'}")
    print(f"  链路                       {'已通' if ready else '不通'}")
    cands = netcfg.candidates()
    print(f"  RNDIS 候选网卡             {len(cands)} 个")
    for a in cands:
        print(f"    - {a.summary}")
    if ready:
        print("\n已经能到设备，不用配。")
        return 0
    if not cands:
        print("\n没找到 Remote NDIS 网卡：插好数据线、开『PC/OTG 有线连接』，"
              "或拔插 USB 让 Windows 重新枚举。")
        return 2

    target = cands[0]
    print(f"\n目标网卡：{target.name}")
    print(f"要执行：  {netcfg.plan_command(target.name)}")
    if dry:
        print("\n[--dry-run] 没有执行。")
        return 0
    if not netcfg.is_admin():
        print("\n需要管理员：正在请求 UAC（请在弹出的窗口点『是』）...")
        ok, msg = netcfg.elevate_and_set(target.name, str(ROOT))
        print(f"  {msg}")
        if not ok:
            print("\n提权未完成。请在**管理员** PowerShell 里粘这一条：")
            print("  " + netcfg.plan_command(target.name))
            return 3
    else:
        rc, out = netcfg.set_static(target.name)
        print(f"  netsh rc={rc} {out}")

    src = netcfg.route_source()
    ready = netcfg.link_ready()
    print(f"\n结果：源地址 {src or '无'}  链路 {'已通' if ready else '仍不通'}")
    if not ready:
        print("网卡配好了但仍不通：把眼镜拔插一次（让它重新走一遍 RNDIS 建链）再试。")
    return 0 if ready else 1


def mode_diag(args) -> int:
    """报告"这个终端能不能画界面"的全部事实。不动设备、不改终端状态。"""
    try:
        console = ui.Console(force_vt=getattr(args, "vt", False))
    except Exception as exc:                                   # noqa: BLE001
        print(f"Console 初始化失败：{exc}")
        return 2
    info = console.diagnose()
    w, h = info.get("size") or console.size()
    print("n3-tui 控制台诊断")
    print("-" * 52)
    for key, val in info.items():
        print(f"  {key:<16} {val}")
    print(f"  {'min_required':<16} {ui._MIN_W}x{ui._MIN_H}")
    ok = info.get("render_mode") in ("vt", "win32") and w >= ui._MIN_W and h >= ui._MIN_H
    print(f"  {'runnable':<16} {'yes' if ok else 'NO'}")
    print("-" * 52)
    # ffmpeg 到底在哪找、每个候选的结果（"说找不到"时看这一段）
    try:
        from . import envcheck

        pro = probe_mod.probe(getattr(args, "tools", None), deep=False)
        print("ffmpeg 查找过程")
        print("-" * 52)
        for line in envcheck.diagnose_ffmpeg(pro.tools_dir):
            print(f"  {line}")
        print("-" * 52)
    except Exception as exc:                                   # noqa: BLE001
        print(f"（ffmpeg 诊断不可用：{exc}）")

    # 眼镜各接口绑的是哪个驱动（"无驱动"时看这一段）
    try:
        st = probe_mod.usb_driver_state()
        status, detail, fix = probe_mod.usb_driver_verdict(st)
        print("USB 驱动绑定")
        print("-" * 52)
        if st.get("interfaces"):
            hw = st.get("hwids") or {}
            for iface, svc in st["interfaces"].items():
                mark = "OK  " if svc.lower() == "libusb0_device" else "    "
                print(f"  {mark} {iface:<8} {svc or '(无)':<16} {hw.get(iface, '')}")
        else:
            print("  （注册表里没有 VID_2CA3&PID_0020：设备没连，或没开 PC/OTG）")
        print(f"  结论  {status}: {detail}")
        if fix:
            print(f"  下一步  {fix}")
        print("-" * 52)
    except Exception as exc:                                   # noqa: BLE001
        print(f"（USB 驱动诊断不可用：{exc}）")
    mode = info.get("render_mode")
    if mode == "win32":
        print("* 用 Win32 字符/属性 API 直接绘制（不依赖 ANSI 转义）。")
        print("  这是 Windows 上的默认方式 —— 之前正是 conhost 把 ESC[..m 当文本打印。")
    elif mode == "vt":
        print("* 用 ANSI/VT 渲染（--vt 或非 Windows）。若屏幕出现 [1;97m 之类，")
        print("  说明这个终端不支持，去掉 --vt 即可自动改用 Win32 直绘。")
    else:
        print("* 这不是可用的控制台（被重定向 / 管道 / IDE 捕获）。")
        print("  请在真正的控制台窗口里运行；或用 python -m n3tui --snapshot 看渲染。")
    if w < ui._MIN_W or h < ui._MIN_H:
        print(f"* 窗口只有 {w}x{h}，至少要 {ui._MIN_W}x{ui._MIN_H}。")
        print("  把窗口拉大；Windows Terminal 可以 Ctrl+滚轮缩小字号。")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # ---- UAC 提权后的子进程路径（只做 netsh，然后立刻退出）----
    if args.set_ip or args.clear_ip:
        from . import netcfg

        name = args.set_ip or args.clear_ip
        if not netcfg.is_admin():
            print("需要管理员权限（UAC 未通过）", file=sys.stderr)
            return 3
        rc, out = (netcfg.set_static(name) if args.set_ip else netcfg.clear(name))
        print(f"[set-ip] rc={rc} {out}".strip())
        if rc != 0:
            return 1
        print(f"[set-ip] 现在: {netcfg.route_source() or '无路由'}"
              f"  链路={'通' if netcfg.link_ready() else '不通'}")
        return 0

    # ---- 驱动重绑（可能需要 UAC；也能以 dry-run 只打印计划）----
    if args.bind_driver:
        from . import envcheck

        return envcheck.bind_driver(dry_run=bool(args.dry_run))

    ui.set_mono(args.mono)
    if args.diag:
        return mode_diag(args)
    if args.fix_net:
        return mode_fix_net(dry=args.dry_run)
    if args.probe:
        return mode_probe(args)
    if args.snapshot and not args.script:
        return mode_snapshot(args)
    if args.script:
        return mode_script(args)

    try:
        console = ui.Console(force_vt=getattr(args, "vt", False))
        app = make_app(args, console)
        if app.tools_dir is None:
            # 找不到 tools 也要能进界面：左边照样可以看教学，只是执行会被拒。
            print("警告：没找到 n3-b-mini/tools，界面可用但无法执行（用 --tools 指定）",
                  file=sys.stderr)
        return app.run()
    except ui.ConsoleUnsupported as exc:
        print("\n[x] " + str(exc))
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception:                                          # noqa: BLE001
        return _crash(locals().get("console"))


def _crash(console: "ui.Console | None") -> int:
    """任何未捕获异常都要留下证据，绝不"闪退无痕"。"""
    import time
    import traceback

    tb = traceback.format_exc()
    path: Path | None = None
    try:
        (ROOT / "logs").mkdir(parents=True, exist_ok=True)
        path = ROOT / "logs" / f"crash-{time.strftime('%Y%m%d-%H%M%S')}.log"
        path.write_text(tb, encoding="utf-8")
    except OSError:
        path = None
    if console is not None:
        try:
            console.leave()
        except Exception:                                      # noqa: BLE001
            pass
    last = tb.strip().splitlines()[-1] if tb.strip() else "(无 traceback)"
    print("\n" + "=" * 70)
    print("[x] n3-tui 崩了。这不是设备的问题，是本程序的 bug。")
    print("    " + last)
    if path is not None:
        print(f"    完整 traceback：{path}")
    else:
        print(tb)
    print("=" * 70)
    try:
        input("按回车退出…")
    except Exception:                                          # noqa: BLE001
        pass
    return 1


if __name__ == "__main__":
    sys.exit(main())
