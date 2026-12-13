# SPDX-License-Identifier: AGPL-3.0-or-later
"""应用层：状态机 + 按键 + 各屏渲染。

屏幕：
  main    主界面（左：流程菜单 / 右：该步说明 / 下：输出）
  obs     OBS 接入地址（本工具的最终产物）
  teach   帮助（流水线 / 退出码 / 故障表，可滚动）
  shell   root 命令台

渲染是"整帧重排"：每次把 rows 拼好交给 Console.paint()，不做增量 diff。
120x40 这个量级完全够快，还避免了光标错位这类玄学 bug。
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from . import clipboard, content, probe as probe_mod, runner, ui
from .content import Ctx, Item

PENDING, OK, FAIL, RUNNING = "pending", "ok", "fail", "running"

ROOT = Path(__file__).resolve().parent.parent

WELCOME = [
    "精简版：只能看链路和出流，布防请用完整版（5571 要先用完整版布防）。"
    if content.is_lite() else
    "先按 1/2/3 自检，再按 4 部署布防；细节看 T 帮助。",
    "链路：4444 通道 -> 部署/布防 -> 中继 -> OBS。",
]

SCREEN_TITLE = {"main": "", "obs": "OBS 接入", "teach": "帮助", "env": "环境准备",
                "shell": "root 命令台", "help": "帮助"}


class App:
    def __init__(self, console: ui.Console, p: probe_mod.Probe, store,
                 tools_dir: Path | None, log_dir: Path | None,
                 dry: bool = False) -> None:
        self.c = console
        self.p = p
        self.store = store
        self.tools_dir = tools_dir
        self.log_dir = log_dir
        self.dry = dry

        saved = {k: v for k, v in store.ctx.items()
                 if k in ("udp_port", "force")}
        self.ctx = Ctx(**saved)

        self.screen = "main"
        self.sel = 0
        self.log_scroll = 0
        self.doc_scroll = 0

        self.job: runner.Job | None = None
        self.job_cursor = 0
        self.service: runner.Job | None = None      # 中继：后台常驻，不占用 job 槽
        self.service_cursor = 0
        self._service_reported = True
        self.last_lines: list[str] = list(WELCOME)
        self._job_reported = True

        self.shell_lines: list[str] = [
            "在下面输入一条命令，回车执行（走 gsh.py，需要 4444 已开）。",
            "例：id / getprop test.applv.enable / netstat -lnt | grep 5571",
        ]
        self.shell_buf = ""
        self.shell_hist: list[str] = []
        self.shell_idx = 0
        self.shell_job: runner.Job | None = None
        self.shell_cursor = 0

        self.confirm_item: Item | None = None
        self.confirm_buf = ""
        self.message: tuple[str, str] = self._initial_message()
        self.quit = False
        self._quit_armed = 0
        self._probe_thread: threading.Thread | None = None
        self._relay_announced = False
        self._relay_ok = False          # 中继是否已经真的出流（有码率）
        self._relay_mbps = ""
        self._relay_nofeed = False      # 连上了但拿不到帧
        self._relay_reason = ""
        self.log_view = "auto"          # auto | job | service（V 键切换）
        self.env_checks: list = []      # envcheck.Check 列表
        self._env_busy = False
        # 后台轻量刷新：插拔眼镜后状态条自动跟上（不用按 R）
        self._watch_stop = threading.Event()
        self._last_hint = ""
        self._watch_start()
        # 新机器上第一条有用信息就是环境检查结论：启动就悄悄跑一遍
        if self.c.snapshot:
            try:
                from . import envcheck

                self.env_checks = envcheck.run(self.tools_dir, self.p)
            except Exception:                                  # noqa: BLE001
                self.env_checks = []
        else:
            self.run_envcheck()

    def _initial_message(self) -> tuple[str, str]:
        w, h = self.c.size()
        if w < 100 or h < 30:
            return (f"窗口 {w}x{h} 偏小（建议 120x30）", "warn")
        return ("", "dim")

    # ==================================================================
    # 生命周期
    # ==================================================================
    def _watch_start(self) -> None:
        """每 2.5 s 刷新一次 USB/RNDIS/4444（只读，很轻）。

        为什么需要：探针是启动那一刻的快照，用户常常"先开界面、后插眼镜"，
        不刷新就会一直显示未枚举（我第一版就是这样，容易误判成坏了）。
        """
        import os

        if os.name != "nt":
            return

        def loop() -> None:
            while not self._watch_stop.wait(2.5):
                if self.job is not None and not self.job.done:
                    continue                    # 任务在跑：别去抢设备/干扰
                try:
                    probe_mod.refresh(self.p)
                except Exception:                                  # noqa: BLE001
                    pass

        threading.Thread(target=loop, name="n3tui-watch", daemon=True).start()
        threading.Thread(target=self._check_stale_client, name="n3tui-stale",
                         daemon=True).start()

    def _check_stale_client(self) -> None:
        """启动时查一次设备侧 5571：有没有"进程已死但连接还在"的残留客户端。

        这个 mod 一次只服务一个 client，且**不会主动踢掉半死连接**。残留一条
        ESTABLISHED，新的中继就连得上但拿不到帧（表现为码率不动 / 反复重连）。
        只能在设备侧重启 UI（『只重布防』）把它清掉。
        """
        import subprocess
        import sys

        if not self.p.shell_open or self.tools_dir is None:
            return
        gsh = self.tools_dir / "gsh.py"
        if not gsh.is_file():
            return
        try:
            r = subprocess.run(
                [sys.executable, "-u", str(gsh), content.PEEK_CMD],
                cwd=str(self.tools_dir), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=25,
            )
            out = (r.stdout or "") + (r.stderr or "")
        except (OSError, subprocess.SubprocessError):
            return
        if "ESTABLISHED" not in out:
            return
        if self.service is not None and not self.service.done:
            return                              # 中继正常在跑，不算残留
        self.last_lines = [f"[stale] {line}" for line in out.strip().splitlines()]
        self.message = ("设备上有残留连接：跑『只重布防』清掉，再起中继", "warn")

    def run(self) -> int:
        self.c.enter()
        last_frame: list[str] | None = None
        last_size = (0, 0)
        last_tick = 0.0
        try:
            while not self.quit:
                for k in self.c.read_keys(0.05):
                    self.handle(k)
                self.tick()

                size_now = self.c.size()
                if size_now != last_size:          # 窗口被拉伸：整屏重排
                    self.c.invalidate()
                    last_size = size_now

                frame = self.render()
                now = time.monotonic()
                # 只在"画面真的变了"时重绘；任务在跑时每秒刷新一次计时
                running = self.job is not None and not self.job.done
                if frame != last_frame or (running and now - last_tick >= 1.0):
                    self.c.paint(frame)
                    last_frame = frame
                    last_tick = now
        finally:
            self._watch_stop.set()
            self.stop_job(silent=True)
            self.stop_service(silent=True)
            self.c.leave()
        return 0

    def tick(self) -> None:
        # 网络没就绪时把"为什么、怎么修"贴在状态行上（自己发现，不用用户猜）
        hint = self.p.rndis_hint
        if hint and hint != self._last_hint and not (self.job and not self.job.done):
            self.message = (hint, "warn")
            self._last_hint = hint
        elif not hint and self._last_hint:
            self.message = ("RNDIS 已就绪", "ok")
            self._last_hint = ""

        # ---- 中继（后台服务）----
        svc = self.service
        if svc is not None:
            chunk, self.service_cursor = svc.since(self.service_cursor)
            if not self._relay_announced:
                for line in chunk:
                    # 中继自己的诊断：连上了但没字节 / 画面冻结
                    if "无任何字节" in line or "[FROZEN]" in line:
                        self._relay_nofeed = True
                        self._relay_reason = ("图传源没在出图（画面冻结）"
                                              if "[FROZEN]" in line
                                              else "连上了但设备没有帧")
                    m = re.search(r"in\s+([\d.]+)\s*Mbps", line)
                    if not m:
                        continue
                    if float(m.group(1)) <= 0:
                        # 有连接、无数据：图传没出图
                        self._relay_nofeed = True
                        if not self._relay_reason:
                            self._relay_reason = "连上了但码率是 0"
                        continue
                    self._relay_announced = True
                    self._relay_ok = True
                    self._relay_nofeed = False
                    self._relay_reason = ""
                    self._relay_mbps = m.group(1)
                    self.store.set_last("relay", 0, svc.log_path)
                    if self.screen != "obs":
                        self.jump("obs")
                    self.message = (f"中继已出流 {self._relay_mbps} Mbps：C 复制地址", "ok")
                    break
                # 15 秒还没码率、也没收到中继的诊断 -> 自己判断并说清楚
                if (not self._relay_ok and not self._relay_nofeed
                        and svc.elapsed > 15):
                    self._relay_nofeed = True
                    self._relay_reason = "15 秒没有码率"
            if svc.done and not self._service_reported:
                self._service_reported = True
                self._relay_ok = False
                self._relay_announced = False
                self._relay_mbps = ""
                code = svc.exit_code
                self.store.set_last("relay", code, svc.log_path)
                self.message = (f"中继已停止（退出码 {code}）",
                                "warn" if code else "dim")

        # ---- 一次性任务 ----
        job = self.job
        if job is not None:
            _, self.job_cursor = job.since(self.job_cursor)
            if job.done and not self._job_reported:
                self._job_reported = True
                self.on_job_done(job)

        sj = self.shell_job
        if sj is not None:
            chunk, self.shell_cursor = sj.since(self.shell_cursor)
            if chunk:
                self.shell_lines.extend(chunk)
            if sj.done:
                self.shell_lines.append(f"[exit {sj.exit_code}]")
                self.store.set_last("shell", sj.exit_code, None)
                self.shell_job = None

    def on_job_done(self, job: runner.Job) -> None:
        code = job.exit_code
        self.store.set_last(job.item_id, code, job.log_path)
        if job.item_id != "shell":
            self.last_lines = job.text(400)

        # 刚装/刚下载完 ffmpeg：必须重新探测（n3env 有"没找到"的缓存）并刷新检查结论
        if job.item_id == "ffmpeg":
            self.p = probe_mod.probe(self.tools_dir, deep=True)
            self.message = ("ffmpeg 已处理：按 1 看环境准备结论", "ok") if code == 0 else \
                           (f"获取 ffmpeg 失败（退出码 {code}），看上面输出", "err")
            self.run_envcheck()
            return

        if job.killed:
            self.message = (f"已停止（退出码 {code}）", "warn")
            return

        if code == 0:
            hint = {"start": "布防完成 -> 下一步：起中继（已是默认选项，回车即可）",
                    "relay": "中继在跑 -> 去 OBS 拉地址（按 O 随时回来看）",
                    "doctor": "链路体检通过",
                    "env": "环境自检完成",
                    "plan": "预检完成，可回主菜单执行『一键部署 + 布防』",
                    "rearm": "重布防完成",
                    "rndis": "RNDIS 已复位，等几秒再试",
                    "peek": "端口状态见输出",
                    "restore": "已清理，建议重启眼镜"}.get(job.item_id, "成功")
            self.message = (f"{hint}（退出码 0，用时 {job.elapsed:.0f}s）", "ok")
            if job.item_id in ("start", "plan"):
                self.select_item("relay" if job.item_id == "start" else "start")
                self.jump("main")
            elif job.item_id == "rearm":
                self.select_item("relay")
                self.jump("main")
            elif job.item_id == "rndis":
                self.select_item("start")
                self.jump("main")
        else:
            self.message = (f"失败：退出码 {code} -> {self.exit_advice(code)}", "err")
            self.jump("main")

        if job.log_path is not None and self.message[1] != "dim":
            self.message = (self.message[0] + f"  |  日志 {job.log_path.name}",
                            self.message[1])

    @staticmethod
    def exit_advice(code: int | None) -> str:
        if code is None:
            return "未知"
        if code < 0:
            return "进程没启动起来，检查 tools 目录与 Python"
        return {int(c): a for c, _, a in content.EXIT_CODES}.get(code, "看日志尾部")

    # ==================================================================
    # 任务
    # ==================================================================
    def start_job(self, item: Item) -> None:
        # 护栏必须放在最前面：中继是"服务"，走的是另一条分支，
        # 之前把它放在分支之后，导致离屏/脚本模式下按中继会真的启动进程。
        if self.c.snapshot and not self.dry:
            self.message = ("离屏模式禁止执行真实命令（加 --dry-run 才能演练）", "err")
            return
        if item.id == "relay":                  # 中继是服务，不是任务
            self.start_service(item)
            return
        if self.job is not None and not self.job.done:
            self.message = (f"『{self.job.label}』在跑：先按 X 停止", "warn")
            return
        if item.kind not in ("run", "confirm", "local"):
            return
        if self.tools_dir is None:
            if self.dry:
                # 演练模式不真的执行，没有 tools 也能把流程走一遍
                pass
            else:
                self.message = ("找不到 n3-b-mini/tools：用 --tools 或环境变量 N3_TOOLS 指过去", "err")
                return
        if self.tools_dir is not None and not (self.tools_dir / item.script).is_file():
            self.message = (f"缺少脚本 {item.script}（{self.tools_dir}）", "err")
            return

        argv = item.argv(self.ctx)
        script, args = argv[0], argv[1:]
        job = runner.start(item.id, item.title, script, args,
                           self.tools_dir, self.log_dir, dry=self.dry)
        self.job = job
        self.job_cursor = 0
        self.log_scroll = 0
        self.last_lines = []
        self._job_reported = False
        self.message = (("DRY " if self.dry else "") + "执行：python " + " ".join(argv), "run")

    def start_service(self, item: Item) -> None:
        """启动中继（后台常驻）。它不占 job 槽，所以其它功能照常可用。"""
        if self.service is not None and not self.service.done:
            self.message = ("中继已经在跑：按 X 停止", "warn")
            self.jump("obs")
            return
        if self.tools_dir is None and not self.dry:
            self.message = ("找不到 n3-b-mini/tools", "err")
            return
        if self.tools_dir is not None and not (self.tools_dir / item.script).is_file():
            self.message = (f"缺少脚本 {item.script}", "err")
            return
        argv = item.argv(self.ctx)
        job = runner.start(item.id, item.title, argv[0], argv[1:],
                           self.tools_dir, self.log_dir, dry=self.dry)
        self.service = job
        self.service_cursor = 0
        self._service_reported = False
        self._relay_announced = False
        self._relay_ok = False
        self._relay_mbps = ""
        self._relay_nofeed = False
        self._relay_reason = ""
        self.jump("obs")
        self.message = (("DRY " if self.dry else "") + "中继启动中…", "run")

    def stop_job(self, silent: bool = False) -> None:
        """X：有一次性任务就先停它，否则停中继。"""
        if self.job is not None and not self.job.done:
            runner.cancel(self.job)
            if not silent:
                self.message = ("正在停止…", "warn")
            return
        self.stop_service(silent)

    def stop_service(self, silent: bool = False) -> None:
        svc = self.service
        if svc is None or svc.done:
            if not silent:
                self.message = ("中继没在跑", "dim")
            return
        runner.cancel(svc)
        self._relay_ok = False
        self._relay_mbps = ""
        if not silent:
            self.message = ("正在停止中继…", "warn")

    # ==================================================================
    # 导航
    # ==================================================================
    def jump(self, screen: str) -> None:
        self.screen = screen
        self.doc_scroll = 0
        if screen == "main":
            self.log_scroll = 0
        else:
            self.message = ("Esc 返回主界面 · Q 退出", "dim")

    def select_item(self, item_id: str) -> None:
        try:
            self.sel = content.MENU_ORDER.index(item_id)
        except ValueError:
            pass

    def item(self) -> Item:
        return content.ITEMS_BY_ID[content.MENU_ORDER[self.sel]]

    def activate(self, item: Item) -> None:
        if item.kind == "screen":
            self.jump(item.target)
            if item.target == "env":
                self.run_envcheck()
            return
        if item.kind == "local":
            self.local_action(item)
            return
        if item.kind == "confirm":
            self.confirm_item = item
            self.confirm_buf = ""
            self.message = (f"危险操作：输入 {item.danger} 再回车，Esc 取消", "warn")
            return
        self.start_job(item)

    # -- 本地动作（不跑子进程的那些） ---------------------------------
    def local_action(self, item: Item) -> None:
        if item.id == "netfix":
            self.do_netfix()
        elif item.id == "selftest":
            self.run_selftest()

    def run_selftest(self) -> None:
        """跑 TUI 自己的离线回归测试（不碰设备）。"""
        if self.job is not None and not self.job.done:
            self.message = (f"『{self.job.label}』在跑：先按 X 停止", "warn")
            return
        if self.c.snapshot and not self.dry:
            self.message = ("离屏模式禁止执行真实命令（加 --dry-run 才能演练）", "err")
            return
        script = ROOT / "selftest.py"
        if not script.is_file():
            self.message = ("找不到 selftest.py", "err")
            return
        self.job = runner.start("selftest", "离线自检", str(script), [],
                                None, None, dry=False)
        self.job_cursor = 0
        self.log_scroll = 0
        self.last_lines = []
        self._job_reported = False
        self.jump("main")
        self.message = ("正在跑离线自检（约 3 秒）…", "run")

    def do_netfix(self) -> None:
        """发现 RNDIS 网卡并配 192.168.60.1/24（必要时走 UAC 提权）。"""
        from . import netcfg

        log: list[str] = []
        if netcfg.link_ready():
            self.message = ("已经能到 192.168.60.2（源地址就在 60 网段），不用配", "ok")
            log.append(f"[net] 源地址 {netcfg.route_source()} -> 已通")
            self.last_lines = log
            return

        cands = netcfg.candidates()
        log.append(f"[net] 找到 {len(cands)} 个 RNDIS 候选网卡")
        for a in cands:
            log.append(f"[net]   {a.summary}")
        if not cands:
            log.append("[net] 没找到 Remote NDIS 网卡 —— 检查：数据线 / PC-OTG 模式 / "
                       "拔插 USB 让 Windows 重新枚举")
            self.last_lines = log
            self.message = ("没找到 RNDIS 网卡：先插线并开 PC 模式，或拔插 USB", "err")
            return

        target = cands[0]
        log.append(f"[net] 目标：{target.name} -> {netcfg.TARGET_IP}/{netcfg.TARGET_MASK}")
        admin = netcfg.is_admin()
        log.append(f"[net] 管理员权限：{'是' if admin else '否（将请求 UAC）'}")

        if admin:
            rc, out = netcfg.set_static(target.name)
            log.append(f"[net] netsh rc={rc} {out}".rstrip())
        else:
            ok, msg = netcfg.elevate_and_set(target.name, str(ROOT))
            log.append(f"[net] 提权执行：{msg}")
            if not ok:
                log.append(f'[net] 手动执行（管理员 PowerShell）：{netcfg.plan_command(target.name)}')
                self.last_lines = log
                self.message = (f"提权失败：{msg}；命令已打在输出区，可手动执行", "err")
                return

        probe_mod.refresh(self.p)
        self.last_lines = log
        if netcfg.link_ready():
            self.message = (f"已配好 {netcfg.TARGET_IP}，链路已通 -> 可以跑『一键部署 + 布防』", "ok")
        else:
            self.message = ("netsh 跑完了但链路还没通：拔插 USB 或重启眼镜后再试", "warn")

    # ==================================================================
    # 按键
    # ==================================================================
    def handle(self, k: ui.Key) -> None:
        if k.name == "ctrl_c":
            self.quit = True
            return
        handler = {"main": self.key_main, "obs": self.key_obs,
                   "teach": self.key_doc, "help": self.key_doc,
                   "env": self.key_env, "shell": self.key_shell}.get(
                       self.screen, self.key_main)
        handler(k)

    def key_main(self, k: ui.Key) -> None:
        if self.confirm_item is not None:
            self.key_confirm(k)
            return
        if k.name == ui.UP:
            self.sel = (self.sel - 1) % len(content.MENU_ORDER)
        elif k.name == ui.DOWN:
            self.sel = (self.sel + 1) % len(content.MENU_ORDER)
        elif k.name == ui.PGUP:
            self.log_scroll = min(self.log_scroll + 5, self._max_scroll())
        elif k.name == ui.PGDN:
            self.log_scroll = max(0, self.log_scroll - 5)
        elif k.name == ui.ENTER:
            self.activate(self.item())
        elif k.name == ui.ESC:
            self.log_scroll = 0
        elif k.is_char:
            self.key_main_char(k.ch.lower())

    def key_main_char(self, cmd: str) -> None:
        if cmd in "123456789" and int(cmd) <= len(content.MENU_ORDER):
            self.sel = int(cmd) - 1
            self.activate(self.item())
        elif cmd == "0" and len(content.MENU_ORDER) >= 10:
            self.sel = 9
            self.activate(self.item())
        elif cmd == "o":
            self.jump("obs")
        elif cmd == "t" or cmd == "h":
            self.jump("teach")
        elif cmd == "f":
            self.ctx.force = not self.ctx.force
            self.store.ctx["force"] = self.ctx.force
            self.store.save()
            self.message = ("--force 已开（忽略 md5/端口等跳过判断）" if self.ctx.force
                            else "--force 已关", "warn" if self.ctx.force else "ok")
        elif cmd == "x":
            self.stop_job()
        elif cmd == "c":
            self.copy_addr("udp")
        elif cmd == "r":
            self.start_reprobe()
        elif cmd == "v":
            order = ["auto", "job", "service"]
            labels = {"auto": "自动", "job": "任务", "service": "中继"}
            self.log_view = order[(order.index(self.log_view) + 1) % 3]
            self.message = (f"输出显示：{labels[self.log_view]}", "dim")
        elif cmd == "q":
            self.ask_quit()

    def key_confirm(self, k: ui.Key) -> None:
        item = self.confirm_item
        assert item is not None
        if k.name == ui.ESC:
            self.confirm_item = None
            self.confirm_buf = ""
            self.message = ("已取消", "dim")
        elif k.name == ui.ENTER:
            ok = self.confirm_buf.strip().upper() == item.danger
            self.confirm_item = None
            self.confirm_buf = ""
            if ok:
                self.start_job(item)
            else:
                self.message = (f"输入不匹配（要 {item.danger}），已取消", "warn")
        elif k.name == ui.BACKSPACE:
            self.confirm_buf = self.confirm_buf[:-1]
        elif k.is_char:
            self.confirm_buf += k.ch

    def ask_quit(self) -> None:
        busy = ((self.job is not None and not self.job.done)
                or (self.service is not None and not self.service.done))
        if busy:
            if self._quit_armed:
                self.quit = True
            else:
                self._quit_armed = 1
                self.message = ("还有任务在跑：再按一次 Q 退出（会一起停）", "warn")
            return
        self.quit = True

    def key_obs(self, k: ui.Key) -> None:
        if k.name == ui.ESC:
            self.jump("main")
        elif k.name == ui.PGUP:
            self.doc_scroll = max(0, self.doc_scroll - 5)
        elif k.name == ui.PGDN:
            self.doc_scroll += 5
        elif k.name == ui.UP:
            self.doc_scroll = max(0, self.doc_scroll - 1)
        elif k.name == ui.DOWN:
            self.doc_scroll += 1
        elif k.is_char:
            cmd = k.ch.lower()
            if cmd == "c":
                self.copy_addr("udp")
            elif cmd == "d":
                self.copy_addr("direct")
            elif cmd == "a":
                self.copy_addr("all")
            elif cmd == "x":
                self.stop_job()
            elif cmd == "n":              # 继续下一步（中继留在后台跑）
                self.jump("main")
            elif cmd == "q":
                self.ask_quit()

    def key_doc(self, k: ui.Key) -> None:
        if k.name == ui.ESC:
            self.jump("main")
        elif k.name == ui.UP:
            self.doc_scroll = max(0, self.doc_scroll - 1)
        elif k.name == ui.DOWN:
            self.doc_scroll += 1
        elif k.name == ui.PGUP:
            self.doc_scroll = max(0, self.doc_scroll - 10)
        elif k.name == ui.PGDN:
            self.doc_scroll += 10
        elif k.name == ui.HOME:
            self.doc_scroll = 0
        elif k.is_char and k.ch.lower() in ("q", "t", "h"):
            self.jump("main")

    def key_shell(self, k: ui.Key) -> None:
        if k.name == ui.ESC:
            self.jump("main")
        elif k.name == ui.ENTER:
            cmd = self.shell_buf.strip()
            if cmd:
                self.shell_hist.append(cmd)
                self.shell_idx = len(self.shell_hist)
                self.shell_buf = ""
                self.run_shell(cmd)
        elif k.name == ui.BACKSPACE:
            self.shell_buf = self.shell_buf[:-1]
        elif k.name == ui.UP and self.shell_hist:
            self.shell_idx = max(0, self.shell_idx - 1)
            self.shell_buf = self.shell_hist[self.shell_idx]
        elif k.name == ui.DOWN and self.shell_hist:
            self.shell_idx = min(len(self.shell_hist), self.shell_idx + 1)
            self.shell_buf = ("" if self.shell_idx >= len(self.shell_hist)
                              else self.shell_hist[self.shell_idx])
        elif k.is_char:
            self.shell_buf += k.ch

    def run_shell(self, cmd: str) -> None:
        if self.shell_job is not None:
            self.message = ("上一条命令还没回", "warn")
            return
        if self.c.snapshot and not self.dry:
            # 同 start_job 的护栏：命令台也是"真实执行"，离屏模式一律拒绝。
            self.message = ("离屏模式禁止执行真实命令（加 --dry-run 才能演练）", "err")
            return
        if self.tools_dir is None:
            self.message = ("找不到 tools 目录", "err")
            return
        self.shell_lines.append("> " + cmd)
        self.shell_job = runner.start("shell", "root 命令", "gsh.py", [cmd],
                                      self.tools_dir, None, dry=self.dry)
        self.shell_cursor = 0

    # -- 环境准备（env 屏）--------------------------------------------
    def run_envcheck(self) -> None:
        """把 6 项前置检查跑一遍（放后台，别卡住按键）。"""
        if self._env_busy:
            return
        self._env_busy = True
        self.env_checks = []

        def work() -> None:
            from . import envcheck

            try:
                self.env_checks = envcheck.run(self.tools_dir, self.p)
            except Exception as exc:                           # noqa: BLE001
                self.message = (f"环境检查出错：{exc}", "err")
            finally:
                self._env_busy = False
                ok, warn, bad = envcheck.summary(self.env_checks)
                if bad:
                    self.message = (f"环境准备：{bad} 项失败 / {warn} 项待处理 → 按 1 查看",
                                    "err")
                elif warn:
                    self.message = (f"环境准备：{ok} 项就绪，{warn} 项待处理 → 按 1 查看",
                                    "warn")
                elif self.env_checks:
                    self.message = ("环境准备：6 项全部就绪", "ok")

        threading.Thread(target=work, name="n3tui-envcheck", daemon=True).start()

    def env_summary(self) -> str:
        from . import envcheck

        if self._env_busy:
            return "检查中…"
        ok, warn, bad = envcheck.summary(self.env_checks)
        return f"{ok} 项就绪 / {warn} 项待处理 / {bad} 项失败"

    def key_env(self, k: ui.Key) -> None:
        from . import envcheck

        if k.name == ui.ESC:
            self.jump("main")
            return
        if k.name == ui.PGUP:
            self.doc_scroll = max(0, self.doc_scroll - 3)
            return
        if k.name == ui.PGDN:
            self.doc_scroll += 3
            return
        if not k.is_char:
            return
        cmd = k.ch.lower()
        if cmd == "r":
            self.message = ("正在重新检查…", "dim")
            self.run_envcheck()
        elif cmd == "f":
            self.fetch_ffmpeg()
        elif cmd == "z":
            import webbrowser

            try:
                webbrowser.open(envcheck.ZADIG_URL)
                self.message = (f"已打开 {envcheck.ZADIG_URL}（选 MI_04 → Install driver）", "ok")
            except Exception as exc:                           # noqa: BLE001
                self.message = (f"打不开浏览器：{exc}；地址 {envcheck.ZADIG_URL}", "warn")
        elif cmd == "b":
            self.bind_driver()
        elif cmd == "i":
            self.open_driver_tool()
        elif cmd == "d":
            import webbrowser

            try:
                webbrowser.open(envcheck.LIBUSB_URL)
                self.message = ("已打开 libusb-win32 下载页（要的是 bin 包，含 inf-wizard.exe）", "ok")
            except Exception as exc:                           # noqa: BLE001
                self.message = (f"打不开浏览器：{exc}；地址 {envcheck.LIBUSB_URL}", "warn")
        elif cmd == "q":
            self.ask_quit()

    def open_driver_tool(self) -> None:
        """启动 inf-wizard.exe / zadig.exe（仓库不携带，需自己放好）。"""
        from . import envcheck

        tool, why = envcheck.find_driver_tool()
        if tool is None:
            self.message = (why, "warn")
            return
        try:
            import subprocess

            subprocess.Popen([str(tool)], cwd=str(tool.parent))
            self.message = (f"已启动 {tool.name}：选 Interface 3~7 → Install", "ok")
        except OSError as exc:
            self.message = (f"启动 {tool.name} 失败：{exc}", "err")

    def bind_driver(self) -> None:
        """重绑驱动：机器上已有驱动包时能自动做（会弹 UAC）。"""
        from . import envcheck

        if self.job is not None and not self.job.done:
            self.message = (f"『{self.job.label}』在跑：先按 X 停止", "warn")
            return
        inf, why = envcheck.find_driver_inf()
        if inf is None:
            self.message = ("这台机器没有可复用的驱动包：先用 Zadig 装一次（按 Z）", "warn")
            return
        script = ROOT / "bind_driver.py"
        if not script.is_file():
            self.message = ("找不到 bind_driver.py", "err")
            return
        self.job = runner.start("bind-driver", "重绑驱动", str(script), [],
                                None, self.log_dir, dry=False)
        self.job_cursor = 0
        self.log_scroll = 0
        self.last_lines = []
        self._job_reported = False
        self.log_view = "job"
        self.message = (f"正在重绑驱动（{inf.name}）…UAC 里点『是』", "run")

    def fetch_ffmpeg(self) -> None:
        """后台任务：winget → 便携版下载。输出进输出面板。"""
        if self.job is not None and not self.job.done:
            self.message = (f"『{self.job.label}』在跑：先按 X 停止", "warn")
            return
        script = ROOT / "fetch_ffmpeg.py"
        if not script.is_file():
            self.message = ("找不到 fetch_ffmpeg.py", "err")
            return
        self.job = runner.start("ffmpeg", "获取 ffmpeg", str(script), [],
                                None, self.log_dir, dry=False)
        self.job_cursor = 0
        self.log_scroll = 0
        self.last_lines = []
        self._job_reported = False
        self.log_view = "job"
        self.message = ("正在获取 ffmpeg（winget 或下载便携版）…", "run")

    # ==================================================================
    # 动作
    # ==================================================================
    def copy_addr(self, which: str) -> None:
        urls = content.obs_urls(self.ctx)
        if which == "udp":
            text = urls["udp"]
        elif which == "direct":
            text = urls["direct"]
        else:
            text = "\n".join([
                "# OBS 媒体源（来源 -> + -> 媒体源，取消『本地文件』）",
                urls["udp"],
                "# 输入格式: mpegts   勾选『硬件解码』",
                f"# 备选 http: {urls['http']}",
                f"# 备选 rtsp: {urls['rtsp']}",
                f"# 设备直连（不推荐，单客户端）: {urls['direct']}",
            ])
        ok, how = clipboard.copy(text)
        if ok:
            self.message = (f"已复制（{how}）：{text.splitlines()[0][:44]}", "ok")
        else:
            self.message = ("复制失败：地址就在屏幕上，手动选中即可", "err")

    def start_reprobe(self) -> None:
        if self._probe_thread is not None and self._probe_thread.is_alive():
            return
        self.message = ("正在重新探测…", "dim")

        def work() -> None:
            try:
                p = probe_mod.probe(self.tools_dir, deep=True)
            except Exception:                                  # noqa: BLE001
                return
            self.p = p
            if p.tools_dir is not None:
                self.tools_dir = p.tools_dir

        self._probe_thread = threading.Thread(target=work, daemon=True)
        self._probe_thread.start()

    # ==================================================================
    # 渲染
    # ==================================================================
    def render(self) -> list[str]:
        w, h = self.c.size()
        if self.c.too_small():
            return self.render_tiny(w, h)
        fn = {"main": self.render_main, "obs": self.render_obs,
              "teach": self.render_teach, "help": self.render_teach,
              "env": self.render_env, "shell": self.render_shell}.get(
                  self.screen, self.render_main)
        rows = fn(w, h)
        return rows[:h]

    # -- 公共部件 ------------------------------------------------------
    def header(self, width: int) -> str:
        left = " n3-tui "
        mid = f" {self.p.tools_name} · {self.ctx.mode_label} · 端口 {self.ctx.stream_port}"
        if self.ctx.force:
            mid += " · --force"
        if self.dry:
            mid += " · DRY"
        if getattr(self.c, "render_mode", "vt") == "legacy":
            mid += " · 兼容模式(无色)"
        right = f"[ {SCREEN_TITLE[self.screen]} ]" if SCREEN_TITLE.get(self.screen) else ""
        room = width - ui.dwidth(right) - 1
        if room < 14:                       # 窄屏：只留名字和屏幕标题
            return ui.pad(ui.THEME["title"] + left + ui.RESET + " "
                          + ui.THEME["dim"] + right + ui.RESET, width)
        return (ui.pad(ui.THEME["title"] + left + mid + ui.RESET, room)
                + " " + ui.THEME["dim"] + right + ui.RESET)

    def status_row(self, width: int) -> str:
        badges = list(self.p.badges(self.ctx.stream_port))
        svc = self.service
        if svc is not None and not svc.done:
            if self._relay_ok:
                badges.append(("中继", f"出流 {self._relay_mbps} Mbps", "ok"))
            elif self._relay_nofeed:
                badges.append(("中继", "等图传", "warn"))
            else:
                badges.append(("中继", f"启动中 {svc.elapsed:.0f}s", "run"))
        job = self.job
        if job is not None and not job.done:
            badges.append(("*", f"{self._short(job.label)} {job.elapsed:.0f}s", "run"))
        # 窄屏按重要性丢项：先丢载荷/网卡/ffmpeg，最后才丢设备与 4444
        for name in ("载荷", "RNDIS", "ffmpeg", str(self.ctx.stream_port)):
            if ui.dwidth(ui.status_text(badges)) <= width:
                break
            badges = [b for b in badges if b[0] != name]
        return ui.status_line(badges, width)

    @staticmethod
    def _short(text: str, limit: int = 14) -> str:
        return text if len(text) <= limit else text[:limit - 1] + "~"

    def notice_row(self, width: int) -> str:
        if self.confirm_item is not None:
            text = (f"确认『{self.confirm_item.title}』？输入 "
                    f"{self.confirm_item.danger} 回车执行，Esc 取消  当前："
                    f"{self.confirm_buf or '_'}")
            return ui.pad(ui.THEME["warn"] + " " + text + ui.RESET, width)
        # 有任务在跑时，这一行常驻显示"在跑什么 / 怎么停"；中继在跑则显示出流状态。
        job = self.job
        if job is not None and not job.done:
            text = (f"* {job.label} 运行中 {job.elapsed:.0f}s · 按 X 停止"
                    + ("  · 中继在后台继续跑" if self._relay_ok else ""))
            return ui.pad(ui.THEME["run"] + " " + text + ui.RESET, width)
        if self._relay_ok:
            text = (f"✓ 中继出流 {self._relay_mbps} Mbps · O 看地址 / C 复制"
                    f" · X 停中继")
            return ui.pad(ui.THEME["ok"] + " " + text + ui.RESET, width)
        if self.service is not None and not self.service.done:
            if self._relay_nofeed:
                why = self._relay_reason or "没有帧"
                text = (f"! 中继在等图传（{why}）：接上图传会自动出流"
                        f" · X 停止 · O 看地址")
                return ui.pad(ui.THEME["warn"] + " " + text + ui.RESET, width)
            text = f"* 中继启动中 {self.service.elapsed:.0f}s · X 停止"
            return ui.pad(ui.THEME["run"] + " " + text + ui.RESET, width)
        if self.service is not None and self.service.done:
            text = f"中继已停止（退出码 {self.service.exit_code}）· 跑『起中继』重起"
            return ui.pad(ui.THEME["warn"] + " " + text + ui.RESET, width)
        text, tone = self.message
        return ui.pad(" " + ui.THEME.get(tone, "") + text + ui.RESET, width)

    def keys_row(self, width: int, entries: list[tuple[str, str]]) -> str:
        return ui.keys_fit(entries, width)

    # -- main ----------------------------------------------------------
    def render_main(self, w: int, h: int) -> list[str]:
        # 输出区高度自适应：120x30 这种经典 conhost 也必须有完整菜单（含分组）
        log_h = 6 if h <= 32 else (9 if h <= 38 else 12)
        log_h = max(5, min(log_h, h - 12))
        body_h = max(8, h - 4 - log_h)
        left_w = min(40, max(26, int(w * 0.30)))
        right_w = w - left_w - 1
        if right_w < 36:                      # 太窄时优先保右栏可读性
            left_w = max(22, w - 37)
            right_w = w - left_w - 1

        rows = [self.header(w), self.status_row(w)]
        left = ui.box("流程", self._menu_lines(left_w - 2, body_h - 2), left_w, body_h)
        right = ui.box("说明 · " + self.item().title,
                       self._tutorial_lines(right_w - 2, body_h - 2), right_w, body_h,
                       title_style="accent")
        rows += ui.hstack([left, [""] * body_h, right], [left_w, 1, right_w])
        rows += self._log_panel(w, log_h)
        rows.append(self.notice_row(w))
        rows.append(self.keys_row(w, [
            ("Up/Dn", "选择"), ("Enter", "执行"), ("O", "地址"),
            ("T", "帮助"), ("F", "强制"), ("X", "停止"), ("V", "输出"),
            ("C", "复制"), ("R", "重探"), ("Q", "退出"),
        ]))
        return rows[:h]

    def _menu_lines(self, width: int, rows: int) -> list[str]:
        """菜单：空间不够时先去掉分组标题，再滚动窗口，**绝不静默截断**。

        分组标题要占 5 行，窗口不高时纯属噪音（用户实测反馈），所以只在
        "装下全部条目后还富余 4 行"时显示。
        """
        entries: list[tuple[str, int, str]] = []
        idx = 0
        for group, ids in content.GROUPS:
            entries.append(("group", -1, group))
            for iid in ids:
                entries.append(("item", idx, iid))
                idx += 1
        items_only = [e for e in entries if e[0] == "item"]
        show_groups = rows >= len(entries) + 4
        data = entries if show_groups else items_only

        sel_pos = next((i for i, e in enumerate(data)
                        if e[0] == "item" and e[1] == self.sel), 0)
        if len(data) > rows and rows > 3:
            use = rows - 2
            start = max(0, min(sel_pos - use // 2, len(data) - use))
            view = data[start:start + use]
            more_top, more_bottom = start > 0, start + use < len(data)
        else:
            view = data
            more_top = more_bottom = False

        out: list[str] = []
        if more_top:
            out.append(ui.THEME["dim"] + ui.pad("   ^ 上面还有", width) + ui.RESET)
        for kind, num, val in view:
            if kind == "group":
                out.append(ui.THEME["dim"] + ui.pad(f"[{val}]", width) + ui.RESET)
                continue
            state = self._item_state(val)
            mark = {RUNNING: "*", OK: "+", FAIL: "x"}.get(state, " ")
            lead = ">" if num == self.sel else " "
            text = f"{lead}{mark} {num + 1:>2} {content.ITEMS_BY_ID[val].title}"
            if num == self.sel:
                out.append(ui.THEME["sel"] + text + ui.RESET)
            elif state in (OK, FAIL, RUNNING):
                tone = {OK: "ok", FAIL: "err", RUNNING: "run"}[state]
                out.append(ui.THEME[tone] + text + ui.RESET)
            else:
                out.append(text)
        if more_bottom:
            out.append(ui.THEME["dim"] + ui.pad("   v 下面还有", width) + ui.RESET)
        return out

    def _item_state(self, item_id: str) -> str:
        # 中继是后台服务：出流了就算成功，不靠"进程退出"。
        if item_id == "relay":
            if self._relay_ok:
                return OK
            if self.service is not None and not self.service.done:
                return RUNNING
            last = self.store.last("relay")
            return (OK if last.get("code") == 0 else FAIL) if last else PENDING
        if self.job is not None and self.job.item_id == item_id:
            if not self.job.done:
                return RUNNING
            return OK if self.job.exit_code == 0 else FAIL
        last = self.store.last(item_id)
        if not last:
            return PENDING
        return OK if last.get("code") == 0 else FAIL

    def _tutorial_lines(self, width: int, rows: int = 0) -> list[str]:
        item = self.item()
        out: list[str] = []
        if self.job is not None and self.job.item_id == item.id and not self.job.done:
            out.append(ui.THEME["run"]
                       + ui.pad(f"* 正在运行（{self.job.elapsed:.0f}s）", width)
                       + ui.RESET)
        if item.expect:
            out.append(ui.THEME["ok"] + ui.pad("判据 " + item.expect, width) + ui.RESET)
            out.append("")
        for raw in item.tutorial:
            out.extend(self.style_line(raw, width))
        if rows and len(out) > rows:
            out = out[:max(0, rows - 1)]
            out.append(ui.THEME["dim"] + ui.pad("…（按 T 看详情）", width)
                       + ui.RESET)
        return out

    @staticmethod
    def style_line(raw: str, width: int) -> list[str]:
        """把 `§ / · / + / ! / >` 前缀的引导行排版成带色文本。"""
        raw = raw.rstrip()
        if not raw:
            return [""]
        if raw.startswith("§ "):
            return [ui.THEME["head"] + ui.pad("== " + raw[2:], width) + ui.RESET]
        tone = None
        if raw.startswith("· "):
            text = "  - " + raw[2:]
        elif raw.startswith("+ "):
            text, tone = "  + " + raw[2:], "ok"
        elif raw.startswith("! "):
            text, tone = "  ! " + raw[2:], "warn"
        elif raw.startswith("> "):
            text, tone = "  > " + raw[2:], "accent"
        else:
            text = raw
        wrapped = ui.wrap(text, width)
        if tone:
            return [ui.THEME[tone] + line + ui.RESET for line in wrapped]
        return wrapped

    def _log_panel(self, w: int, height: int) -> list[str]:
        src = self._log_source()
        inner = height - 2
        total = len(src)
        if self.log_scroll == 0:
            start = max(0, total - inner)
        else:
            start = max(0, total - inner - self.log_scroll)
        view = src[start:start + inner]
        while len(view) < inner:
            view.append("")
        title = "输出"
        tag = self._log_tag()
        if tag:
            title += f" · {tag}"
        if self.job is not None:
            state = "完成" if self.job.done else "运行中"
            title = f"输出 · {self.job.label} · {state}"
            if self.job.done:
                title += f" · 退出码 {self.job.exit_code} · {self.job.elapsed:.1f}s"
            if self.job.log_path is not None:
                title += f" · {self.job.log_path.name}"
        elif self.service is not None:
            state = "运行中" if not self.service.done else "已停"
            title = f"输出 · 中继 · {state}"
        if self.log_scroll:
            title += f"  [上滚 {self.log_scroll} 行]"
        if tag != "中继" and self.service is not None and not self.service.done:
            title += "  (中继在后台)"
        return ui.box(title, [self._log_line(line, w - 2) for line in view],
                      w, height, title_style="dim")

    def _log_line(self, line: str, width: int) -> str:
        """按内容上色；超宽行截断而不折行（保持面板行数稳定）。"""
        tone = None
        low = line.lower()
        if line.startswith("# exit="):
            tone = "ok" if "exit=0" in line else "err"
        elif line.startswith("[tui]"):
            tone = "err"
        elif "[ ok ]" in low or low.startswith("[relay] 已连上"):
            tone = "ok"
        elif "[warn]" in low or "[fail]" in low or "error" in low or "失败" in line:
            tone = "warn"
        elif line.startswith(">"):
            tone = "accent"
        body = ui.pad(ui.clip(line, width), width)
        return (ui.THEME[tone] + body + ui.RESET) if tone else body

    def _log_source(self) -> list[str]:
        if self.log_view == "service" and self.service is not None:
            return self.service.text(800)
        if self.log_view == "job" and self.job is not None:
            return self.job.text(800)
        if self.job is not None:
            return self.job.text(800)
        if self.service is not None:
            return self.service.text(800)
        return self.last_lines

    def _log_tag(self) -> str:
        if self.log_view == "service" and self.service is not None:
            return "中继"
        if self.log_view == "job" and self.job is not None:
            return "任务"
        return "任务" if self.job is not None else ("中继" if self.service else "")

    def _max_scroll(self) -> int:
        return max(0, len(self._log_source()) - 2)

    # -- obs -----------------------------------------------------------
    def render_obs(self, w: int, h: int) -> list[str]:
        urls = content.obs_urls(self.ctx)
        running = (self.service is not None and not self.service.done)
        body: list[str] = []
        body.append(ui.THEME["head"] + "把这一行粘进 OBS 的『媒体源』：" + ui.RESET)
        body.append("")
        body.append(ui.THEME["sel"] + ui.pad("  " + urls["udp"] + "  ", w - 4) + ui.RESET)
        body.append("")
        body.append("  输入格式（Input Format）：mpegts        硬件解码：勾选")
        body.append("")
        if running and self._relay_ok:
            body.append(ui.THEME["ok"]
                        + f"  + 中继已出流 {self._relay_mbps} Mbps —— OBS 直接拉就行。"
                        + ui.RESET)
        elif running and self._relay_nofeed:
            body.append(ui.THEME["warn"]
                        + f"  ! 中继在等图传（{self._relay_reason or '没有帧'}）："
                          f"接上图传会自动出流。" + ui.RESET)
        elif running:
            body.append(ui.THEME["warn"]
                        + "  ! 中继已启动，但还没看到码率：等几秒；一直没动静就看图传。"
                        + ui.RESET)
        else:
            body.append(ui.THEME["warn"]
                        + "  ! 中继没在跑：先回主菜单执行『起中继』，否则 OBS 会黑屏。"
                        + ui.RESET)
        body.append("")
        body.append(ui.THEME["head"] + "OBS 里的操作" + ui.RESET)
        for s in content.OBS_STEPS:
            body.extend(ui.wrap("  " + s, w - 4))
        body.append("")
        body.append(ui.THEME["dim"]
                    + "  直连设备地址不推荐（单客户端，会和 OBS 抢）；"
                      "中继换 --listen-url 时可用：" + ui.RESET)
        body.append(f"  http  {urls['http']}")
        body.append(f"  rtsp  {urls['rtsp']}")
        body.append(f"  直连  {urls['direct']}")
        body.append("")
        body.append(ui.THEME["dim"] + "  这条链路没有音频（只有视频）。" + ui.RESET)

        doc_h = max(6, h - 4)
        window = body[self.doc_scroll:self.doc_scroll + (doc_h - 2)]
        rows = [self.header(w), self.status_row(w)]
        rows += ui.box("OBS 接入地址", window, w, doc_h, title_style="accent")
        rows.append(self.notice_row(w))
        rows.append(self.keys_row(w, [("C", "复制地址"), ("D", "复制直连"),
                                      ("A", "复制全部说明"), ("N", "继续 / 返回"),
                                      ("X", "停止中继"), ("PgUp/PgDn", "滚动"),
                                      ("Q", "退出")]))
        return rows[:h]

    # -- 环境准备 ------------------------------------------------------
    def render_env(self, w: int, h: int) -> list[str]:
        from . import envcheck

        style = {"ok": "ok", "warn": "warn", "fail": "err", "skip": "dim"}
        mark = {"ok": "[ok]  ", "warn": "[warn]", "fail": "[FAIL]", "skip": "[skip]"}
        body: list[str] = []
        if self._env_busy:
            body.append("检查中…")
        elif not self.env_checks:
            body.append("还没跑检查：按 R 开始。")
        else:
            for c in self.env_checks:
                tone = style.get(c.status, "dim")
                line = (f"{mark.get(c.status, '[?]   ')} "
                        f"{ui.pad(c.title, 14)} {c.detail}")
                body.append(ui.THEME[tone] + ui.pad(line, w - 4) + ui.RESET)
                if c.fix and c.status != envcheck.OK:
                    for seg in ui.wrap("        → " + c.fix, w - 4):
                        body.append(ui.THEME["dim"] + seg + ui.RESET)
        body.append("")
        body.append(ui.THEME["head"] + self.env_summary() + ui.RESET)
        # 驱动没绑好时，把"只装一次"的四步直接贴在屏上（简洁版）
        usb_bad = any(c.id == "usb" and c.status in (envcheck.FAIL, envcheck.WARN)
                      for c in self.env_checks)
        if usb_bad:
            body.append("")
            body.append(ui.THEME["head"] + "驱动只装一次：" + ui.RESET)
            for line in envcheck.DRIVER_GUIDE:
                for seg in ui.wrap("  " + line, w - 4):
                    body.append(ui.THEME["dim"] + seg + ui.RESET)
        body.append("")
        from . import envcheck as _ec

        tool, _why = _ec.find_driver_tool()
        tip = ("驱动没绑：B 重绑（有包时）/ I 启动 inf-wizard / Z 打开 Zadig"
               if not tool else
               "驱动没绑：B 重绑，或按 I 启动 inf-wizard")
        body.append(ui.THEME["dim"] + "  ffmpeg 缺失按 F 获取；" + tip + ui.RESET)
        if content.is_lite():
            body.append(ui.THEME["warn"]
                        + "  精简版不能布防：5571 需先用完整版布防过一次。" + ui.RESET)

        doc_h = max(6, h - 4)
        window = body[self.doc_scroll:self.doc_scroll + (doc_h - 2)]
        rows = [self.header(w), self.status_row(w)]
        rows += ui.box("环境准备（新机器先看这里）", window, w, doc_h, title_style="accent")
        rows.append(self.notice_row(w))
        rows.append(self.keys_row(w, [("R", "重查"), ("F", "ffmpeg"), ("B", "重绑"),
                                      ("I", "驱动工具"), ("D", "下载页"),
                                      ("Z", "Zadig"), ("Esc", "返回"), ("Q", "退出")]))
        return rows[:h]

    # -- teach ---------------------------------------------------------
    def render_teach(self, w: int, h: int) -> list[str]:
        body: list[str] = []
        for title, lines in content.chapters(self.ctx):
            body.append("")
            if title:
                body.append(ui.THEME["head"] + "== " + title + ui.RESET)
            for line in lines:
                if not line:
                    body.append("")
                    continue
                body.extend(ui.wrap("  " + line, w - 4))
        body.append("")
        body.append(ui.THEME["head"] + "== 快捷键" + ui.RESET)
        for key, desc in content.HELP_KEYS:
            body.append(f"  {key:<10} {desc}")

        doc_h = max(6, h - 4)
        self.doc_scroll = min(self.doc_scroll, max(0, len(body) - (doc_h - 2)))
        window = body[self.doc_scroll:self.doc_scroll + (doc_h - 2)]
        rows = [self.header(w), self.status_row(w)]
        rows += ui.box("帮助", window, w, doc_h, title_style="accent")
        rows.append(self.notice_row(w))
        rows.append(self.keys_row(w, [("Up/Dn", "滚动"), ("PgUp/PgDn", "翻页"),
                                      ("Home", "回顶"), ("Esc", "返回"), ("Q", "退出")]))
        return rows[:h]

    # -- shell ---------------------------------------------------------
    def render_shell(self, w: int, h: int) -> list[str]:
        box_h = max(6, h - 4)
        rows_in = box_h - 2                      # 面板内部可用行数
        show = max(1, rows_in - 2)               # 输出区（留 1 空行 + 1 输入行）
        lines = self.shell_lines[-show:]
        view = [self._log_line(line, w - 2) for line in lines]
        while len(view) < show:
            view.append("")
        blink = "_" if self.c.snapshot or int(time.monotonic() * 2) % 2 == 0 else " "
        view.append("")
        view.append(ui.THEME["accent"]
                    + ui.pad("> " + self.shell_buf + blink, w - 2) + ui.RESET)
        rows = [self.header(w), self.status_row(w)]
        rows += ui.box("root 命令台 · 4444（无认证，用完重启眼镜）", view, w, box_h,
                       title_style="accent")
        rows.append(self.notice_row(w))
        rows.append(self.keys_row(w, [("Enter", "执行"), ("Up/Dn", "历史"),
                                      ("Esc", "返回"), ("Q", "退出")]))
        return rows[:h]

    # -- 兜底 ----------------------------------------------------------
    def render_tiny(self, w: int, h: int) -> list[str]:
        msg = ["终端太小，先把窗口拉大一点。", "",
               f"当前 {w}x{h}，至少需要 {ui._MIN_W}x{ui._MIN_H}。", "",
               "Windows：拖窗口右下角，或 Alt+Enter 全屏。"]
        out = [""] * max(0, (h - len(msg)) // 2)
        out += [ui.pad(ui.THEME["warn"] + line + ui.RESET, w) for line in msg]
        return out[:h]
