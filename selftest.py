#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""selftest.py —— 不需要设备、不需要 TTY 的回归测试。

跑法：

    python selftest.py            # 全部检查，结束时 PASS / FAIL
    python selftest.py -v         # 顺带打印每项细节

覆盖的东西：
  1. 内容完整性：菜单/GROUPS 一致、退出码表齐全、每个 argv 构造合法、
     RCE payload 长度不超 254（n3-b-mini 那侧硬限制）；
  2. 排版：在 120x36 / 100x28 / 80x22 三种尺寸下每个屏幕都能渲染，
     且没有任何一行超过终端宽度（宽字符按 2 列算）；
  3. 干跑：一次完整的 job 生命周期（dry）——状态、日志、收尾消息；
  4. 真跑：通过 runner 跑 n3env.py（read-only、不碰设备），验证管道/日志/退出码；
  5. 离屏/脚本模式不许碰真设备这条护栏。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

from n3tui import content, probe as probe_mod, runner, store as store_mod, ui
from n3tui.app import App

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT / ".selftest-tmp"      # 刻意放在项目内：不依赖系统临时目录权限
SIZES = [(120, 36), (100, 28), (80, 22)]
LITE = content.is_lite()          # 精简版（打包分发用）里不少断言要放宽

results: list[tuple[bool | None, str, str]] = []   # None = 跳过


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((bool(ok), name, detail))
    return bool(ok)


def skip(name: str, reason: str = "") -> None:
    """依赖缺失时的"跳过"：既不算过，也不算错。

    没有 n3-b-mini 的机器上，界面/渲染/文案这些照样要能验证，
    但"跑 n3env.py"这类必须有 tools 的项就跳过，而不是报红。
    """
    results.append((None, name, reason))


def build(tmp: Path, size=(120, 36)) -> App:
    console = ui.Console(snapshot_size=size, snapshot=True)
    tools, _ = probe_mod.find_tools("")
    p = probe_mod.probe(tools, deep=True)
    st = store_mod.Store(tmp / "state.json")
    return App(console, p, st, p.tools_dir or tools, tmp / "logs", dry=True)


# ---------------------------------------------------------------------------


def test_content() -> None:
    ids = [i.id for i in content.ITEMS]
    check(len(ids) == len(set(ids)), "菜单 id 唯一", f"{len(ids)} 项")
    grouped = [iid for _, group in content.GROUPS for iid in group]
    check(sorted(grouped) == sorted(ids), "GROUPS 覆盖全部 item",
          f"groups={len(grouped)} items={len(ids)}")
    check(content.MENU_ORDER == grouped, "MENU_ORDER 与 GROUPS 顺序一致")

    codes = {int(c) for c, _, _ in content.EXIT_CODES}
    # 7 是 A 模式（录制占用编码器）专用，本工具不提供 A 模式，所以不在表里
    check(codes >= set(range(0, 9)) - {7}, "退出码表覆盖 0-8（除 7）",
          f"有 {sorted(codes)}")

    # argv 合法性
    ctx = content.Ctx()
    problems = []
    for item in content.ITEMS:
        if item.kind not in ("run", "confirm"):
            continue
        argv = item.argv(ctx)
        if not argv or argv[0] != item.script:
            problems.append(f"{item.id}: argv 起点不是 script")
        if any(a is None for a in argv):
            problems.append(f"{item.id}: argv 含 None")
        if "--bitrate" in argv:
            problems.append(f"{item.id}: 不该出现 --bitrate（只有 B 模式）")
        if "--mode" in argv and argv[argv.index("--mode") + 1] != "videoout":
            problems.append(f"{item.id}: --mode 必须是 videoout")
        if item.script == "run_rce.py":
            payload = argv[argv.index("--cmd") + 1]
            if not payload.startswith("foo;"):
                problems.append(f"{item.id}: --cmd 必须以 foo; 开头")
            if len(payload) > 254:
                problems.append(f"{item.id}: --cmd 长度 {len(payload)} > 254")
    check(not problems, "argv 构造合法（且只走 B 模式）", "; ".join(problems))

    # 只保留 B 模式：任何地方都不该再出现 A 模式的痕迹
    leaks = []
    for item in content.ITEMS:
        blob = "\n".join(item.tutorial) + " " + " ".join(item.argv(ctx))
        for token in ("encstream", "5573", "--bitrate", "vc8000", "A 模式"):
            if token in blob:
                leaks.append(f"{item.id}:{token}")
    for i, (title, lines) in enumerate(content.chapters(ctx)):
        blob = title + "\n" + "\n".join(lines) + "\n" + "\n".join(content.PIPELINE)
        for token in ("encstream", "5573", "码率文件", "vc8000"):
            if token in blob:
                leaks.append(f"chapter{i}:{token}")
    check(not leaks, "没有 A 模式残留", ",".join(leaks[:6]))

    urls = content.obs_urls(ctx)
    check(urls["direct"].endswith(":5571"), "设备直连地址固定 5571", urls["direct"])
    check(ctx.stream_port == 5571, "stream_port 固定 5571")
    check(not hasattr(ctx, "mode"), "Ctx 没有 mode 字段（只有 B 模式）")

    # 每个 item 都有短提示；除纯文档页外都要有成功判据
    empty = [i.id for i in content.ITEMS if not i.tutorial]
    check(not empty, "每个菜单项都有短提示", ",".join(empty))
    missing = [i.id for i in content.ITEMS
               if i.kind in ("run", "confirm", "local") and not i.expect]
    check(not missing, "可执行项都有成功判据", ",".join(missing))
    # 短提示必须真的短：右侧窄栏只有几行，长文一律进帮助页
    long = [(i.id, len(i.tutorial)) for i in content.ITEMS if len(i.tutorial) > 3]
    check(not long, "短提示不超过 3 条", str(long))
    check(any(i.detail for i in content.ITEMS), "长解释放进了 detail（帮助页）")


def test_layout(tmp: Path) -> None:
    for size in SIZES:
        app = build(tmp, size)
        screens = ["main", "obs", "teach", "shell", "env"]
        for screen in screens:
            app.jump(screen)
            rows = app.render()
            w, h = size
            over = [(i, ui.dwidth(r)) for i, r in enumerate(rows) if ui.dwidth(r) > w]
            check(len(rows) == h and not over,
                  f"{size[0]}x{size[1]} {screen} 渲染",
                  f"rows={len(rows)} 超宽={over[:3]}")

    # 每一项的右栏引导都能排版（切过去不报错、不出超宽行）
    app = build(tmp)
    for item in content.ITEMS:
        app.jump("main")
        app.select_item(item.id)
        try:
            rows = app.render()
            bad = [ui.dwidth(r) for r in rows if ui.dwidth(r) > 120]
            check(not bad, f"引导排版 {item.id}", f"超宽 {bad[:3]}")
        except Exception as exc:                               # noqa: BLE001
            check(False, f"引导排版 {item.id}", repr(exc))

    # 极窄终端走兜底屏而不是崩
    tiny = build(tmp, (60, 16))
    rows = tiny.render()
    check(any("太小" in ui._CSI_RE.sub("", r) for r in rows), "极小终端有兜底提示")


def test_wrap() -> None:
    line = "把这一行粘进 OBS 的媒体源，然后勾选硬件解码，缓冲区 1MB 左右即可。"
    for width in (10, 20, 33, 60):
        out = ui.wrap(line, width)
        ok = all(ui.dwidth(x) <= width for x in out) and "".join(out).replace(" ", "") == \
            line.replace(" ", "")
        check(ok, f"wrap 宽度 {width}", f"{len(out)} 行")


def test_no_clip(tmp: Path) -> None:
    """最常见的不满：小窗口下菜单被截断却毫无提示。这里把它钉死。"""
    for size, expect_all in (((120, 30), True), ((100, 28), True)):
        app = build(tmp / f"clip{size[0]}", size)
        rows = app.render()
        text = "\n".join(ui._CSI_RE.sub("", r) for r in rows)
        missing = [i.title for i in content.ITEMS if i.title not in text]
        check(not missing, f"{size[0]}x{size[1]} 菜单无截断", ",".join(missing))

    # 80x24 放不下 13 项：必须出现滚动提示，而不是静默少几项
    app = build(tmp / "clip80", (80, 24))
    text = "\n".join(ui._CSI_RE.sub("", r) for r in app.render())
    shown = sum(1 for i in content.ITEMS if i.title in text)
    if LITE:
        check(shown >= len(content.ITEMS), "80x24 精简版能显示全部条目",
              f"显示 {shown}/{len(content.ITEMS)} 项")
    else:
        check(shown >= 9 and ("下面还有" in text), "80x24 用滚动窗口而非截断",
              f"显示 {shown} 项")

    # 短提示必须在右栏完整显示（不再靠"看详情"兜底）
    app.jump("main")
    app.select_item("start" if not LITE else "doctor")
    right = "\n".join(ui._CSI_RE.sub("", r) for r in app.render())
    shown = sum(1 for line in app.item().tutorial
                if line.lstrip("·+!> ").strip()[:12] in right)
    check(shown >= 1, "右栏能显示短提示", f"{shown}/{len(app.item().tutorial)}")

    # 按键栏不能出现半句提示
    for width in (80, 100, 120):
        bar = ui.keys_fit([("Up/Dn", "选择"), ("Enter", "执行"), ("Q", "退出")], width)
        check(ui.dwidth(bar) <= width, f"按键栏 {width} 不超宽")


def test_console_guard() -> None:
    """渲染模式：win32 走 Win32 API、vt 走转义、none 必须明确报错。"""
    c = ui.Console(snapshot=True)
    c.snapshot = False
    real_draw, real_legacy = ui._win32_draw, ui._legacy_paint
    calls: list[str] = []
    ui._win32_draw = lambda lines, prev, w, h: (calls.append("win32"), True)[1]
    ui._legacy_paint = lambda rows: (calls.append("legacy"), True)[1]
    try:
        c.render_mode = "none"
        try:
            c.enter()
            check(False, "render_mode=none 时 enter() 抛 ConsoleUnsupported")
        except ui.ConsoleUnsupported:
            check(True, "render_mode=none 时 enter() 抛 ConsoleUnsupported")

        c.render_mode = "win32"
        try:
            c.enter()
            check("legacy" in calls, "win32 模式 enter() 用 Win32 清屏（不写转义）")
        except ui.ConsoleUnsupported:
            check(False, "win32 模式不该抛")

        c.render_mode = "win32"
        c.paint(["hello"])
        check("win32" in calls, "win32 模式 paint() 走 _win32_draw")

        # 尺寸：真实尺寸决定"太小"，布局尺寸夹到最小值（避免算出负数）
        c.snapshot = True
        c._fixed = (60, 16)
        c.size()
        check(c.too_small() and (c.raw_w, c.raw_h) == (60, 16),
              "离屏：真实尺寸严格生效", f"raw={c.raw_w}x{c.raw_h}")

        real_ws = ui._window_size
        ui._window_size = lambda: (60, 16)
        try:
            c2 = ui.Console()                  # 非 snapshot：会走 _setup_win
            check(c2.too_small() and c2.width >= ui._MIN_W and c2.height >= ui._MIN_H,
                  "极小窗口：布局尺寸夹到最小值",
                  f"raw={c2.raw_w}x{c2.raw_h} layout={c2.width}x{c2.height} "
                  f"mode={c2.render_mode}")
            check(c2.render_mode == "win32", "Windows 默认降级到 Win32 直绘",
                  c2.render_mode)
        finally:
            ui._window_size = real_ws
    finally:
        ui._win32_draw, ui._legacy_paint = real_draw, real_legacy
        c.snapshot = True
        c._restored = True


def test_ansi_survives() -> None:
    """回归测试：曾经 _sanitize 把 ESC 当控制字符删掉，屏幕上就成了字面量 [1;97m。"""
    styled = "\x1b[1;97mX\x1b[0m"
    check(ui._sanitize(styled) == styled, "_sanitize 原样保留 ANSI 序列",
          repr(ui._sanitize(styled)))
    check(ui._sanitize("a\tb") == "a    b", "制表符仍展开成空格")
    check(ui._sanitize("a\x07b") == "a b", "其它控制字符仍被替换")
    check(ui._sanitize("\u00b7\u2192") == "-->", "不确定宽度字符仍替换成 ASCII",
          repr(ui._sanitize("\u00b7\u2192")))

    # 端到端：离屏画一帧，帧里必须还能看到颜色序列（说明没有被清理掉）
    c = ui.Console(snapshot_size=(40, 3), snapshot=True)
    c.paint([ui.THEME["title"] + "hi" + ui.RESET, "", ""])
    check("\x1b[" in c.last_frame(), "离屏帧保留转义序列（否则屏幕上会出现 [1;97m）")
    check(ui.dwidth(c.last_frame().split("\n")[0] if "\n" in c.last_frame()
                    else c.last_frame()[:40]) <= 40, "离屏帧宽度不超界")


def test_probe_refresh() -> None:
    """后台刷新只能动"会变的那几项"，别把 ffmpeg 之类慢探测结果冲掉。"""
    tools, _ = probe_mod.find_tools("")
    p = probe_mod.Probe(tools_dir=tools)
    p.ffmpeg = "FAKE-FFMPEG"
    p.usb_nodes = 999
    probe_mod.refresh(p)
    check(p.ffmpeg == "FAKE-FFMPEG", "refresh 保留 ffmpeg 结果")
    if tools is None:
        skip("refresh 刷新了 USB 节点数", "没有 n3-b-mini/tools")
    else:
        check(isinstance(p.usb_nodes, int) and p.usb_nodes != 999,
              "refresh 刷新了 USB 节点数", f"usb_nodes={p.usb_nodes}")
    check(isinstance(p.rndis_local, bool) and isinstance(p.shell_open, bool),
          "refresh 刷新了网络/4444 状态")


def test_netcfg() -> None:
    """网卡发现必须无副作用、无权限也能跑；改 IP 那步必须靠 UAC。"""
    from n3tui import netcfg

    check(isinstance(netcfg.is_admin(), bool), "is_admin 返回布尔")
    check(netcfg.mask_to_prefix("255.255.255.0") == 24, "掩码转前缀 24")
    check(netcfg.mask_to_prefix("255.0.255.0") is None, "非连续掩码被拒")
    cands = netcfg.candidates()                    # 只读注册表，不需要权限
    check(isinstance(cands, list), "网卡发现不抛异常", f"{len(cands)} 个候选")
    if cands:
        a = cands[0]
        check(bool(a.name) and bool(a.description), "候选网卡有连接名与描述", a.summary)
        check(a.rank == min(c.rank for c in cands), "候选按驱动描述优先级排序")
    cmd = netcfg.plan_command("以太网 2")
    check("netsh" in cmd and "source=static" in cmd and "192.168.60.1" in cmd,
          "手抄命令完整", cmd)
    check(isinstance(netcfg.link_ready(), bool), "link_ready 返回布尔")


def test_relay_advance(tmp: Path) -> None:
    """中继是**后台服务**：永远不会 done，也不该占住其它功能。"""
    app = build(tmp)
    app.jump("main")
    app.select_item("relay")
    job = runner.Job(item_id="relay", label="起中继", argv=[], cwd=None)
    job.done = False
    job.append("[relay] 已连上设备 192.168.60.2:5571")
    app.service = job                  # 服务槽，不是 job 槽
    app.service_cursor = 0
    app._service_reported = False
    app._relay_announced = False
    app.tick()
    check(app.screen == "main", "还没码率行时先不动", app.screen)

    job.append("[relay] in   14.8 Mbps  connects:1 rearms:0 rtsp-restarts:0")
    app.tick()
    check(app.screen == "obs", "一有码率行就自动跳到 OBS 页", app.screen)
    check(app._relay_announced, "跳转只发生一次")
    check(app._item_state("relay") == "ok", "出流后菜单里中继变绿（不等进程结束）",
          app._item_state("relay"))
    check(app._relay_mbps == "14.8", "记住了码率", app._relay_mbps)
    text = "\n".join(app.render())
    check("14.8" in text, "状态条/页面显示码率")

    app.jump("main")
    job.append("[relay] in   15.1 Mbps  connects:1 rearms:0 rtsp-restarts:0")
    app.tick()
    check(app.screen == "main", "之后不再强行跳走", app.screen)

    # 中继在跑时，其它功能必须还能用（这就是"占住输出口"的问题）
    app.jump("main")
    app.select_item("env")
    app.activate(app.item())
    if app.job is None:
        skip("中继在跑时仍可启动其它任务", "没有 n3-b-mini/tools")
    else:
        check(True, "中继在跑时仍可启动其它任务", app.job.label)
    check(app.service is not None and not app.service.done, "中继没被顶掉")


def test_no_wizard(tmp: Path) -> None:
    """新手向导已移除：菜单/帮助/按键里都不该再有它。"""
    check(not any(i.id == "wizard" for i in content.ITEMS), "菜单里没有新手向导")
    check(all("wizard" not in g for _, g in content.GROUPS), "分组里没有向导")
    check(not any(k.upper() == "W" for k, _ in content.HELP_KEYS), "帮助里没有 W 键")
    text = "\n".join(ui._CSI_RE.sub("", r) for r in build(tmp).render())
    check("向导" not in text, "主界面不出现『向导』字样")
    check("wizard" not in "".join(n for n in dir(build(tmp)) if not n.startswith("__")),
          "App 没有向导相关属性")


def test_relay_nofeed(tmp: Path) -> None:
    """图传没接时不能只是干等：底行要说清"在等什么"。"""
    app = build(tmp)
    svc = runner.Job(item_id="relay", label="起中继", argv=[], cwd=None)
    svc.done = False
    svc.append("[relay] 已连上设备 192.168.60.2:5571")
    svc.append("[relay] 已连上设备但 10 s 无任何字节 —— 编码器没有帧")
    svc.append("[relay] in    0.0 Mbps  connects:1 rearms:0 rtsp-restarts:0")
    app.service = svc
    app._service_reported = False
    app._relay_announced = False
    app.tick()
    check(app._relay_nofeed and not app._relay_ok, "认出『连上了但没帧』")
    text = "\n".join(ui._CSI_RE.sub("", r) for r in app.render())
    check("等图传" in text, "底行/状态条说清在等图传")
    check(app._item_state("relay") == "running", "菜单项仍是运行中（没有假绿）",
          app._item_state("relay"))

    # 图传接上后自动转绿
    svc.append("[relay] in   12.4 Mbps  connects:1 rearms:0 rtsp-restarts:0")
    app.tick()
    check(app._relay_ok and not app._relay_nofeed, "出流后清掉『等图传』状态")
    check(app._relay_mbps == "12.4", "记住码率", app._relay_mbps)


def test_devtools_bootstrap() -> None:
    """devtools 里的脚本必须能直接 `python devtools\\x.py` 跑（新机器上踩过）。"""
    scripts = sorted((ROOT / "devtools").glob("*.py"))
    if not scripts:
        skip("有 devtools 脚本", "分发版不含 devtools/")
        return
    check(bool(scripts), "有 devtools 脚本", f"{len(scripts)} 个")
    for dev in scripts:
        text = dev.read_text(encoding="utf-8")
        check("sys.path.insert" in text or "sys.path.append" in text,
              f"{dev.name} 自带 sys.path 引导")


def test_envcheck(tmp: Path) -> None:
    """环境准备：6 项检查必须都能跑通并给出合法状态。"""
    from n3tui import envcheck

    p = probe_mod.probe(None, deep=False)
    checks = envcheck.run(p.tools_dir, p)
    ids = [c.id for c in checks]
    check(len(checks) == 6, "环境检查有 6 项", str(len(checks)))
    check(ids == ["python", "mods", "ffmpeg", "usb", "dji", "rndis"],
          "检查项顺序固定", ",".join(ids))
    bad = [c.id for c in checks if c.status not in
           (envcheck.OK, envcheck.WARN, envcheck.FAIL, envcheck.SKIP)]
    check(not bad, "状态只用 ok/warn/fail/skip", ",".join(bad))
    ok, warn, fail = envcheck.summary(checks)
    check(ok + warn + fail == 6, "汇总数字相加等于总数", f"{ok}+{warn}+{fail}")
    # 没有故障项时不能有空的 fix；有故障项必须给下一步
    nofix = [c.id for c in checks if c.status in (envcheck.WARN, envcheck.FAIL) and not c.fix]
    check(not nofix, "待处理/失败项都给了下一步", ",".join(nofix))

    # 屏幕能渲染，且不超宽
    app = build(tmp / "env")
    app.env_checks = checks
    app._env_busy = False
    app.jump("env")
    rows = app.render()
    w, h = 120, 36
    check(len(rows) == h, "env 屏行数", str(len(rows)))
    check(all(ui.dwidth(r) <= w for r in rows), "env 屏不超宽")
    text = "\n".join(ui._CSI_RE.sub("", r) for r in rows)
    check("环境准备" in text and "R 重查" in text, "env 屏有标题与按键提示")

    # 驱动没绑好时，屏上要直接给出"只装一次"的四步（简洁版）
    app.env_checks = [
        envcheck.Check("usb", "USB / 驱动", envcheck.FAIL, "MI_04 绑的是 USBSTOR",
                       "按 B/I 绑驱动"),
    ]
    bad_text = "\n".join(ui._CSI_RE.sub("", r) for r in app.render())
    check("驱动只装一次" in bad_text, "驱动没绑时显示安装指引")
    check(len(envcheck.DRIVER_GUIDE) == 4, "指引是 4 步",
          str(len(envcheck.DRIVER_GUIDE)))
    check(all(len(g) <= 60 for g in envcheck.DRIVER_GUIDE), "每步都不长（简洁）",
          str(max(len(g) for g in envcheck.DRIVER_GUIDE)))
    check(envcheck.LIBUSB_URL.startswith("https://"), "下载地址是 https")


def test_winpath(tmp: Path) -> None:
    """把注册表 PATH 合并进来：解决"装完 ffmpeg 但进程 PATH 是旧的"。"""
    from n3tui import runner, winpath

    proc = winpath.process_path_dirs()
    reg = winpath.registry_path_dirs()
    check(isinstance(proc, list) and isinstance(reg, list), "能同时读到进程/注册表 PATH",
          f"进程 {len(proc)} 项，注册表 {len(reg)} 项")
    merged = winpath.merged_dirs()
    check(len(merged) >= len(proc), "合并后不少于进程 PATH", f"{len(merged)} 项")
    lowered = [p.lower().rstrip("\\") for p in merged]
    check(len(lowered) == len(set(lowered)), "合并后没有重复目录")
    for d in proc:
        if d.lower().rstrip("\\") not in lowered:
            check(False, "进程 PATH 的每一项都还在", d)
            break
    else:
        check(True, "进程 PATH 的每一项都还在")

    # 子进程环境必须带上合并后的 PATH（否则 n3env/n3_relay 也看不到 ffmpeg）
    env = runner._child_env()
    child_dirs = {p.lower().rstrip("\\") for p in winpath._split(env.get("PATH", ""))}
    missing = [d for d in proc if d.lower().rstrip("\\") not in child_dirs]
    check(not missing, "子进程 PATH 保留原有目录", ",".join(missing[:3]))

    # 找 ffmpeg 的兜底扫描：拿真实的 ffmpeg 做一个"另一个目录"来扫
    # （不能拿 python.exe 冒充——venv 里的 python.exe 是启动器，复制走就起不来了）
    real_ff = probe_mod.probe(probe_mod.find_tools("")[0], deep=True).ffmpeg
    if not real_ff:
        skip("兜底扫描 ffmpeg", "本机没有 ffmpeg 可复制")
    else:
        fake = tmp / "fakebin"
        fake.mkdir(parents=True, exist_ok=True)
        target = fake / "ffmpeg.exe"
        try:
            os.link(real_ff, target)             # 同卷硬链接，几乎瞬时
        except OSError:
            try:
                shutil.copy2(real_ff, target)
            except OSError as exc:
                skip("兜底扫描 ffmpeg", f"造不出候选：{exc}")
                target = None
        if target is not None:
            hit = probe_mod.scan_dirs_for_ffmpeg([str(fake)])
            check(hit is not None and Path(hit).name.lower() == "ffmpeg.exe",
                  "能在给定目录里扫到 ffmpeg", str(hit))
    check(probe_mod.scan_dirs_for_ffmpeg([str(tmp / "空目录")]) is None,
          "没有 ffmpeg 的目录返回 None")
    ok, why = probe_mod.validate_exe(str(tmp / "不存在.exe"))
    check(not ok and why, "坏候选会返回原因", why)


def test_exe_cache(tmp: Path) -> None:
    """n3env 的 _EXE_CACHE 会把"没找到"记成 None，装完 ffmpeg 后必须能重查。"""
    tools = probe_mod.find_tools("")[0]
    if tools is None:
        skip("ffmpeg 缓存失效", "没有 tools 目录")
        return
    try:
        import sys as _sys

        if str(tools) not in _sys.path:
            _sys.path.insert(0, str(tools))
        import n3env  # type: ignore
    except Exception as exc:                                   # noqa: BLE001
        skip("ffmpeg 缓存失效", f"import n3env 失败：{exc}")
        return
    cache = getattr(n3env, "_EXE_CACHE", None)
    if not isinstance(cache, dict):
        skip("ffmpeg 缓存失效", "n3env 没有 _EXE_CACHE")
        return
    real = probe_mod.probe(tools, deep=True).ffmpeg
    if not real:
        skip("ffmpeg 缓存失效", "本机没有 ffmpeg 可比对")
        return
    cache[("ffmpeg", "")] = None                 # 伪造"上次没找到"
    check(n3env.find_ffmpeg() is None, "缓存里的 None 确实会挡住重查")
    probe_mod.reset_exe_cache(tools)
    check(n3env.find_ffmpeg() is not None, "清缓存后能重新找到 ffmpeg")


def test_ffmpeg_paths_agree(tmp: Path) -> None:
    """复现"环境准备找得到、离线自检找不到"：两条路径必须是同一个结果。

    根因有三个，逐个钉住：
      1. n3env 的 _EXE_CACHE 会把"没找到"永久缓存 → 重新探测前必须清；
      2. 环境准备/离线自检各走各的查找链 → 统一成 probe.resolve_ffmpeg；
      3. has_decoder / find_ffprobe 抛异常会把"已找到的 ffmpeg"整个吞掉。
    """
    tools = probe_mod.find_tools("")[0]
    if tools is None:
        skip("两条路径一致", "没有 tools 目录")
        return
    try:
        if str(tools) not in sys.path:
            sys.path.insert(0, str(tools))
        import n3env  # type: ignore
    except Exception as exc:                                   # noqa: BLE001
        skip("两条路径一致", f"import n3env 失败：{exc}")
        return

    cache = getattr(n3env, "_EXE_CACHE", None)
    if not isinstance(cache, dict):
        skip("两条路径一致", "n3env 没有 _EXE_CACHE")
        return

    # 1) 毒化缓存，模拟"先探测过一次、当时没找到"
    cache[("ffmpeg", "")] = None
    p = probe_mod.probe(tools, deep=True)
    check(p.ffmpeg is not None, "缓存里有 None 时 probe 仍能找到", str(p.ffmpeg))
    hit, source = probe_mod.resolve_ffmpeg(tools)
    check(hit == p.ffmpeg, "resolve_ffmpeg 与 probe 结果一致",
          f"{hit} vs {p.ffmpeg} ({source})")
    from n3tui import envcheck

    check(envcheck._existing_ffmpeg(tools) == p.ffmpeg,
          "环境准备与离线自检结果一致")
    if p.ffmpeg is None:
        return

    # 2) 附加信息炸了也不能把 ffmpeg 吞掉
    real = n3env.has_decoder

    def boom(*_a, **_k):
        raise RuntimeError("故意炸")

    try:
        n3env.has_decoder = boom
        ff, _pr, _cuvid, notes = probe_mod._probe_ffmpeg(tools)
        check(ff == p.ffmpeg, "has_decoder 抛异常时仍返回 ffmpeg", str(ff))
        check(any("解码器探测失败" in n for n in notes), "并在 notes 里说明原因",
              " | ".join(notes))
    finally:
        n3env.has_decoder = real


def test_usb_driver_state(tmp: Path) -> None:
    """驱动绑定判定：注册表读取不抛异常，且三种状态都有明确说法。"""
    from n3tui import probe as pm

    st = pm.usb_driver_state()
    check(isinstance(st, dict) and "interfaces" in st, "能读 USB 驱动状态",
          f"present={st.get('present')} ifaces={len(st.get('interfaces') or {})}")
    if st.get("interfaces"):
        names = list(st["interfaces"])
        check(all(n == "（父节点）" or n.startswith("MI_") for n in names),
              "接口名解析正确", ",".join(names))
    # 三种构造出来的状态都要有"下一步"
    cases = [
        {"present": False, "interfaces": {}, "libusb_ifaces": [], "wrong": {}, "error": ""},
        {"present": True, "interfaces": {"MI_04": "USBSTOR"}, "libusb_ifaces": [],
         "wrong": {"MI_04": "USBSTOR"}, "error": ""},
        {"present": True, "interfaces": {f"MI_0{i}": "libusb0_device" for i in (3, 4, 5, 6, 7)},
         "libusb_ifaces": ["MI_03", "MI_04", "MI_05", "MI_06", "MI_07"], "wrong": {},
         "error": ""},
    ]
    want = ["warn", "fail", "ok"]
    for case, expect in zip(cases, want):
        status, detail, fix = pm.usb_driver_verdict(case)
        check(status == expect, f"判定 {expect}", f"{status} / {detail}")
        if expect != "ok":
            check(bool(fix), f"{expect} 时给出了下一步", fix)


def test_driver_bind(tmp: Path) -> None:
    """驱动重绑：能找到驱动包、计划是 pnputil、dry-run 不动系统。"""
    from n3tui import envcheck

    inf, why = envcheck.find_driver_inf()
    check(isinstance(why, str) and bool(why), "能给出驱动包检索结论", why[:60])
    if inf is None:
        skip("驱动包已安装可复用", "这台机器没装过该驱动包")
        skip("重绑计划是 pnputil", "没有驱动包")
        return
    check(inf.suffix.lower() == ".inf" and inf.is_file(), "找到的驱动包存在", str(inf))
    plan = envcheck.bind_plan(inf)
    check(len(plan) == 2 and plan[0][0] == "pnputil" and "/add-driver" in plan[0],
          "重绑计划用 pnputil /add-driver", " ".join(plan[0]))
    check("/scan-devices" in plan[1], "第二步行 scan-devices", " ".join(plan[1]))
    # dry-run 必须只打印、不执行
    before = envcheck.find_driver_inf()[0]
    envcheck.bind_driver(dry_run=True)          # 机器已绑好时会直接返回，安全
    check(envcheck.find_driver_inf()[0] == before, "dry-run 不改变系统状态")

    # 驱动工具（inf-wizard/zadig）仓库不携带，但要能查、且查不到时给指引
    tool, why = envcheck.find_driver_tool()
    check(isinstance(why, str) and bool(why), "能给出驱动工具检索结论", why[:70])
    if tool is None:
        check("inf-wizard" in why or "libusb-win32" in why,
              "找不到工具时说明去哪拿", why[:70])


def test_usb_report(tmp: Path) -> None:
    """导出脚本能跑出完整报告（这是给别人对比用的，不能缺段）。"""
    import importlib.util

    path = ROOT / "devtools" / "usb_report.py"
    if not path.is_file():
        skip("usb_report 能加载", "分发版不含 devtools/")
        return
    check(path.is_file(), "有 usb_report.py")
    spec = importlib.util.spec_from_file_location("usb_report", path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)                            # type: ignore[union-attr]
    except Exception as exc:                                    # noqa: BLE001
        check(False, "usb_report 能加载", repr(exc))
        return
    text = mod.build(fast=True)          # 完整模式要跑 pnputil/签名校验，约 10 秒
    check(isinstance(text, str) and len(text) > 400, "报告不为空", f"{len(text)} 字符")
    for sec in ("## 1. 各接口绑定的驱动", "## 2. libusb0 枚举", "## 3. 内核驱动文件",
                "## 4. 驱动服务", "## 5. 驱动包（INF）", "## 6. 随包分发的用户态 DLL",
                "## 7. 怎么复测"):
        if sec not in text:
            check(False, "报告章节齐全", sec)
            break
    else:
        check(True, "报告章节齐全")
    check("USB\\VID_2CA3&PID_0020" in text, "报告里有硬件 ID")


def test_no_undefined_names() -> None:
    """静态扫一遍：每个模块里用到的裸名都必须是导入过/定义过的。

    这条是"NameError: name 'probe' is not defined"换来的——运行到那一行才炸，
    而且是在打包后的 exe 里。这里用 ast 提前抓，代价接近零。
    """
    import ast
    import builtins

    bad: list[str] = []
    for path in sorted((ROOT / "n3tui").glob("*.py")) + [ROOT / "selftest.py"]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = set(dir(builtins)) | {"__name__", "__file__", "__doc__",
                                      "__package__", "__spec__", "__loader__"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    names.add((a.asname or a.name).split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names.add(node.id)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                names.add(node.name)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                names.update(node.names)
            elif isinstance(node, ast.comprehension):
                for t in ast.walk(node.target):
                    if isinstance(t, ast.Name):
                        names.add(t.id)
            elif isinstance(node, ast.Attribute):
                pass
            elif isinstance(node, ast.alias):
                names.add((node.asname or node.name).split(".")[0])
        for node in ast.walk(tree):
            if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                    and node.id not in names):
                bad.append(f"{path.name}:{node.lineno} {node.id}")
    check(not bad, "没有未定义的裸名（NameError 的根源）", ", ".join(sorted(set(bad))[:5]))


def test_menu_groups(tmp: Path) -> None:
    """分组标题只在"装下全部条目还有富余"时出现；低窗口不许有。"""
    if LITE:
        skip("分组标题随空间显隐", "精简版只有 8 项，低窗口也装得下")
        return
    for h, expect in ((22, False), (30, False), (36, False), (40, False), (48, True)):
        p = probe_mod.probe(None, deep=False)
        c = ui.Console(snapshot_size=(120, h), snapshot=True)
        app = App(c, p, store_mod.Store(tmp / f"g{h}.json"), p.tools_dir, None, dry=True)
        rows = [ui._CSI_RE.sub("", r) for r in app.render()]
        heads = [r for r in rows if "[开始]" in r or "[出流]" in r]
        check(bool(heads) == expect, f"h={h} 分组标题{'显示' if expect else '不显示'}",
              f"实际 {len(heads)} 个")
    # 无论显不显示，15 项都要能到达（滚动不算截断）
    p = probe_mod.probe(None, deep=False)
    c = ui.Console(snapshot_size=(120, 22), snapshot=True)
    app = App(c, p, store_mod.Store(tmp / "gscroll.json"), p.tools_dir, None, dry=True)
    seen: set[int] = set()
    for _ in range(20):
        seen.add(app.sel)
        app.handle(ui.Key(ui.DOWN))
    check(len(seen) >= len(content.MENU_ORDER), "低窗口下也能走遍全部菜单项",
          f"到过 {len(seen)}/{len(content.MENU_ORDER)} 项")


def test_license_compliance() -> None:
    """AGPL 合规：随包分发的两个 .so 必须有对应源码，且许可/署名齐全。"""
    e420z = ROOT / "vendor" / "n3-b-mini" / "third_party" / "e420z"
    payloads = ["n3mods.so", "n3videoout.so"]
    for name in payloads:
        check((e420z / "payloads" / name).is_file(), f"载荷存在 {name}")
    src = e420z / "src"
    check((src / "modloader" / "n3mods.c").is_file(),
          "n3mods.so 的源码在仓库内（modloader/n3mods.c）")
    check((src / "mods" / "h264" / "videoout.c").is_file(),
          "n3videoout.so 的源码在仓库内（mods/h264/videoout.c）")
    omx = list((src / "mods" / "h264" / "include").glob("OMX_*.h"))
    check(len(omx) >= 5, "OMX 头文件齐全（能编译）", f"{len(omx)} 个")
    check((src / "sdk" / "include" / "natartos_common.h").is_file(),
          "编译所需的 natartos_common.h 在仓库内")
    check((src / "LICENSE").is_file(), "src 目录里带 AGPL 文本")

    lic = (ROOT / "LICENSE").read_text(encoding="utf-8", errors="ignore")
    check("GNU AFFERO GENERAL PUBLIC LICENSE" in lic, "根 LICENSE 是 AGPL-3.0")
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8", errors="ignore")
    check("E420Z" in notice and "DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP" in notice,
          "NOTICE 里有 E420Z 署名与链接（AGPL §7）")
    check("AGPL" in notice, "NOTICE 声明了整体 AGPL")

    # 打包时也必须带上许可与署名（AGPL/LGPL 要求随二进制提供）
    build_file = ROOT / "release" / "build.py"
    if not build_file.is_file():
        skip("打包清单包含许可文件", "分发版不含 release/build.py")
        build_file = None
    build_py = build_file.read_text(encoding="utf-8") if build_file else ""
    for need in ("LICENSE", "NOTICE", "licenses"):
        if build_file is None:
            break
        check(f'"{need}"' in build_py, f"打包清单包含 {need}")
    check((ROOT / "licenses" / "libusb-win32-LGPL-3.0.txt").is_file(),
          "LGPL 文本在仓库内（libusb0.dll 的许可义务）")


def test_lite_mode(tmp: Path) -> None:
    """精简版（分发用）：菜单去掉提权/写设备项，打包也不含那些脚本。"""
    import os
    import subprocess

    code = ("from n3tui import content;"
            "print(len(content.MENU_ORDER));"
            "print(','.join(content.MENU_ORDER))")
    env = dict(os.environ, N3_LITE="1")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, cwd=str(ROOT), env=env,
                       encoding="utf-8", errors="replace")
    out = (r.stdout or "").splitlines()
    check(bool(out) and out[0].strip() == "8", "精简版菜单是 8 项",
          (out[0] if out else (r.stderr or "")[:80]))
    ids = set(out[1].split(",")) if len(out) > 1 else set()
    bad = ids & content.LITE_EXCLUDE
    check(not bad, "精简版不含部署/root/RCE 项", ",".join(sorted(bad)))
    need = {"envcheck", "doctor", "relay", "obs", "netfix", "teach", "selftest"}
    check(need <= ids, "精简版保留了看链路与出流", ",".join(sorted(need - ids)))
    check(len(content.MENU_ORDER) == (8 if LITE else 15),
          "菜单条数与模式一致", f"{len(content.MENU_ORDER)}（lite={LITE}）")

    build_file = ROOT / "release" / "build.py"
    if not build_file.is_file():
        skip("精简版打包排除 RCE 脚本", "分发版不含 release/build.py")
        return
    build_py = build_file.read_text(encoding="utf-8")
    for name in ("n3_start.py", "gsh.py", "run_rce.py", "opendji_duml"):
        check(name in build_py, f"精简版打包排除 {name}")


def test_job_dry(tmp: Path) -> None:
    app = build(tmp)
    app.jump("main")
    run_id = "start" if not LITE else "doctor"
    app.select_item(run_id)
    app.activate(app.item())
    app.tick()
    job = app.job
    if job is None:
        # 没有 n3-b-mini 时 start_job 会拒绝（这也是正确行为），别把它算成失败
        skip("dry job 全生命周期", "没有 n3-b-mini/tools")
        return
    check(job.done, "dry job 立即完成")
    check(job.exit_code == 0, "dry job 退出码 0")

    # ffmpeg 任务收尾会重新探测并刷新检查（这里曾因少写 probe_mod 崩过）
    saved_msg = app.message
    ff_job = runner.Job(item_id="ffmpeg", label="获取 ffmpeg", argv=[], cwd=None)
    ff_job.exit_code = 0
    ff_job.done = True
    ff_job.append("[ffmpeg] 完成")
    try:
        app.on_job_done(ff_job)
        check(True, "ffmpeg 任务收尾不崩")
        check("ffmpeg" in app.message[0], "ffmpeg 收尾给了提示", app.message[0])
    except Exception as exc:                                   # noqa: BLE001
        check(False, "ffmpeg 任务收尾不崩", repr(exc))
    finally:
        app.message = saved_msg        # 别影响后面关于"下一步建议"的断言
    check(bool(app.last_lines), "dry job 有输出", f"{len(app.last_lines)} 行")
    if LITE:
        check("完成" in app.message[0] or "通过" in app.message[0],
              "精简版跑完有结论", app.message[0])
    else:
        check("起中继" in app.message[0], "成功后自动建议下一步", app.message[0])
    check(app.job.log_path is not None and app.job.log_path.is_file(), "日志已落盘",
          str(app.job.log_path))
    check(app.store.last(run_id).get("code") == 0, "状态里记下了本次结果",
          f"{run_id} -> {app.store.last(run_id)}")


def test_guard(tmp: Path) -> None:
    """离屏模式必须拒绝真实执行（这是我自己踩过的坑，必须有测试盯住）。"""
    app = build(tmp)
    app.dry = False                      # 假装用户没加 --dry-run
    app.jump("main")
    app.select_item("start" if not LITE else "doctor")
    before = time.time()
    app.activate(app.item())
    check(app.job is None and "禁止" in app.message[0],
          "离屏模式拒绝真实执行", app.message[0])
    check(time.time() - before < 1.0, "拒绝时没有启动任何进程")

    # 命令台也必须拦（gsh 会真的连到设备上的 root shell）
    app.jump("shell")
    app.run_shell("id")
    check(app.shell_job is None and "禁止" in app.message[0],
          "离屏模式拒绝命令台执行", app.message[0])

    # 中继也要拦：它是"服务"分支，曾经因为护栏顺序错了偷偷真启动
    app.jump("main")
    app.select_item("relay")
    app.activate(app.item())
    check(app.service is None and "禁止" in app.message[0],
          "离屏模式拒绝启动中继（服务分支）", app.message[0])


def test_real_runner(tmp: Path) -> None:
    """真跑 n3env.py：只读自检，不碰设备，用来验证子进程管道与日志。"""
    tools, _ = probe_mod.find_tools("")
    if tools is None:
        skip("真跑 n3env.py", "没有 n3-b-mini/tools")
        return
    if not (tools / "n3env.py").is_file():
        skip("真跑 n3env.py", "缺 n3env.py")
        return
    job = runner.start("env", "环境自检", "n3env.py", [], tools, tmp / "logs")
    deadline = time.time() + 90
    while not job.done and time.time() < deadline:
        time.sleep(0.05)
    text = "\n".join(job.text(200))
    check(job.done, "真跑 n3env.py 结束", f"{job.elapsed:.1f}s")
    check("n3env self-test" in text, "收到子进程首行输出")
    check(job.exit_code in (0, 1), "退出码合理（0=PASS / 1=WARN）", str(job.exit_code))
    check(job.log_path is not None and job.log_path.is_file()
          and job.log_path.stat().st_size > 100, "真跑日志有内容",
          str(job.log_path))

    # 绝对路径脚本（TUI 自己的 selftest.py 走的就是这条路）也要能跑
    tiny = tmp / "tiny_abs.py"
    tiny.write_text("print('abs-ok')\n", encoding="utf-8")
    job2 = runner.start("abs", "绝对路径", str(tiny), [], None, None)
    deadline = time.time() + 30
    while not job2.done and time.time() < deadline:
        time.sleep(0.05)
    text2 = "\n".join(job2.text(50))
    check("abs-ok" in text2 and job2.exit_code == 0,
          "绝对路径脚本能真跑（不被当成 dry-run）", f"exit={job2.exit_code}")


def test_store(tmp: Path) -> None:
    path = tmp / "st.json"
    s = store_mod.Store(path)
    s.ctx["udp_port"] = 6000
    s.set_last("start", 3, None)
    s2 = store_mod.Store(path)
    check(s2.ctx.get("udp_port") == 6000, "store 持久化 udp_port")
    check(s2.last("start").get("code") == 3, "store 持久化上次结果")
    path.write_text("{ 坏 json", encoding="utf-8")
    s3 = store_mod.Store(path)
    check(s3.ctx.get("udp_port") == 5000, "坏状态文件回落到默认值")


def test_probe() -> None:
    tools, tried = probe_mod.find_tools("")
    if tools is None:
        skip("tools 探测", "没有 n3-b-mini/tools，只验界面部分")
        return
    check(True, "自动找到 n3-b-mini/tools", str(tools))
    p = probe_mod.probe(tools, deep=True)
    check(not p.missing_scripts, "tools 里脚本齐全", ",".join(p.missing_scripts))
    check(p.ffmpeg is not None, "探测到 ffmpeg", str(p.ffmpeg))
    check(p.usb_nodes >= 0, "USB 探测不抛异常", f"{p.usb_nodes} 个节点")
    d = probe_mod.as_dict(p)
    check("stream_port" in d and "not probed" in d["stream_port"],
          "stream 端口探测被明确禁用")
    check(bool(p.tools_name) and len(p.tools_name) < 60, "状态条用的短目录名", p.tools_name)


# ---------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    with_scratch = SCRATCH
    shutil.rmtree(with_scratch, ignore_errors=True)
    with_scratch.mkdir(parents=True, exist_ok=True)
    try:
        for fn in (test_content, test_wrap, test_probe, test_probe_refresh,
                   test_netcfg, test_no_undefined_names, test_license_compliance):
            try:
                fn()
            except Exception as exc:                           # noqa: BLE001
                check(False, f"{fn.__name__} 崩溃", repr(exc))
        for fn in (test_layout, test_no_clip, test_job_dry, test_guard, test_store,
                   test_relay_advance, test_relay_nofeed, test_no_wizard,
                   test_envcheck, test_winpath, test_exe_cache,
                   test_ffmpeg_paths_agree, test_usb_driver_state,
                   test_driver_bind, test_usb_report, test_menu_groups,
                   test_lite_mode):
            try:
                fn(with_scratch / fn.__name__)
            except Exception as exc:                           # noqa: BLE001
                check(False, f"{fn.__name__} 崩溃", repr(exc))
        try:
            test_ansi_survives()
            test_console_guard()
            test_devtools_bootstrap()
        except Exception as exc:                               # noqa: BLE001
            check(False, "渲染/devtools 测试崩溃", repr(exc))
        try:
            test_real_runner(with_scratch / "real")
        except Exception as exc:                               # noqa: BLE001
            check(False, "test_real_runner 崩溃", repr(exc))
    finally:
        shutil.rmtree(with_scratch, ignore_errors=True)

    failed = [r for r in results if r[0] is False]
    skipped = [r for r in results if r[0] is None]
    for ok, name, detail in results:
        if ok is not True or args.verbose:
            mark = "ok  " if ok else ("skip" if ok is None else "FAIL")
            print(f"[{mark}] {name}" + (f"  ({detail})" if detail else ""))
    passed = len(results) - len(failed) - len(skipped)
    print(f"\n{passed} passed / {len(skipped)} skipped / {len(failed)} failed / "
          f"{len(results)} total")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
