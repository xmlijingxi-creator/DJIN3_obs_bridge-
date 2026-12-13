# SPDX-License-Identifier: AGPL-3.0-or-later
"""内容层：菜单模型 + 短提示 + 详细帮助。

排版原则：
* `Item.tutorial` 是右侧窄栏里的**短提示**，最多 3 条，只讲"做什么 / 判据 / 出错按哪"；
* `Item.detail` 是长解释，只在『帮助』页（按 T）里出现，按需可滚动；
* 全局表格（退出码 / 故障 / 前置 / 流水线）同样只放帮助页。

改文案不用动布局代码。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

VIDEOOUT_PORT = 5571
SHELL_PORT = 4444
DEVICE_HOST = "192.168.60.2"
LOCAL_HOST = "127.0.0.1"


@dataclass
class Ctx:
    """运行期上下文。只有 B 模式（videoout）一条路线，所以端口是固定的。"""

    udp_port: int = 5000
    force: bool = False

    @property
    def stream_port(self) -> int:
        return VIDEOOUT_PORT

    @property
    def mode_label(self) -> str:
        return "B / videoout"


@dataclass
class Item:
    id: str
    title: str
    kind: str = "run"                       # run | screen | local | confirm
    script: str = ""
    args: Callable[[Ctx], list[str]] | None = None
    target: str = ""
    danger: str = ""
    group: str = ""
    expect: str = ""                        # 一行成功判据
    tutorial: list[str] = field(default_factory=list)   # 右侧短提示（≤3 条）
    detail: list[str] = field(default_factory=list)     # 帮助页里的长解释
    long_running: bool = False

    def argv(self, ctx: Ctx) -> list[str]:
        if not self.script:
            return []
        return [self.script] + (self.args(ctx) if self.args else [])


# ---------------------------------------------------------------------------
# 全局表格（只出现在帮助页）
# ---------------------------------------------------------------------------

EXIT_CODES: list[tuple[str, str, str]] = [
    ("0", "成功", "端口已在监听"),
    ("1", "本地环境错误", "缺 mod 文件 / 找不到 ffmpeg"),
    ("2", "没枚举到设备", "数据线 / PC-OTG 模式 / 关 Assistant 2"),
    ("3", "网络或 shell 起不来", "按『配置网卡 IP』；或拔插 USB / 重启眼镜"),
    ("4", "UI 杀不掉", "人工重启眼镜后再跑"),
    ("5", "mod 没加载", "看 n3mods.log；/vendor 里要有 .so"),
    ("6", "布防失败，端口未监听", "多是图传没出图；或重启眼镜清 stale lock"),
    ("8", "充电启动模式", "拔线，长按电源开机，UI 起来后再插线"),
]

FAIL_TABLE: list[tuple[str, str]] = [
    ("顶部 RNDIS 是 169.254.x", "按『配置网卡 IP』配 192.168.60.1/24（需 UAC）"),
    ("退出码 3", "先配置网卡；仍不行拔插 USB 重枚举网卡"),
    ("退出码 6", "先确认图传在出图；再试 11 只重布防"),
    ("端口在听但 0 帧", "图传没连/没出图；或 Air Unit 过热掉线"),
    ("OBS 黑屏", "先起中继；或右键媒体源『重新启动』"),
    ("中继码率不涨 / 反复重连", "设备上有僵尸连接：『只重布防』后重起中继"),
    ("5571 连不上", "没布防：跑一次『一键部署 + 布防』"),
    ("没有声音", "这条链路本来就没有音频"),
]

CHECKLIST: list[tuple[str, str, str]] = [
    ("cable", "数据线已插稳（能传数据）", "枚举不到设备时先换线。"),
    ("pcmode", "眼镜已开 PC/OTG 有线连接", "设置 → 关于 → OTG；USB 上应出现 2ca3:0020。"),
    ("nodji", "DJI Assistant 2 已关闭", "它会独占 MI_04，脚本拿不到 DUML 通道。"),
    ("net", "PC 网卡有 192.168.60.1/24", "没有就跑『配置网卡 IP』（需 UAC）。"),
    ("link", "Air Unit 已连接并出图", "没有实时图传就没有码流（端口会听但 0 帧）。"),
    ("obs", "OBS Studio 已安装", "最终消费端，不需要插件。"),
]

OBS_STEPS: list[str] = [
    "1. 来源 + → 媒体源（不是『视频采集设备』）",
    "2. 取消勾选『本地文件』",
    "3. 粘贴下面的地址",
    "4. 输入格式 mpegts，勾『硬件解码』→ 确定",
    "5. 右下角『开始录制』/『启动虚拟摄像头』",
]

PIPELINE: list[str] = [
    "[1] 通道   枚举 2ca3:0020 → RNDIS → RCE 起 4444",
    "[2] 部署   上传 mod → 装 /vendor（唯一可 exec）",
    "[3] 加载   停 UI → 清锁 → 单实例带 preload 起 UI",
    "[4] 布防   拉起 app-liveview → touch marker → 5571",
    "[5] 中继   独占 5571 → ffmpeg -c copy → udp 5000",
    "[6] OBS    媒体源拉 udp → 预览 / 录制 / 虚拟摄像头",
]


def obs_urls(ctx: Ctx) -> dict[str, str]:
    return {
        "udp": f"udp://{LOCAL_HOST}:{ctx.udp_port}?pkt_size=1316",
        "http": f"http://{LOCAL_HOST}:8080",
        "rtsp": f"rtsp://{LOCAL_HOST}:8554/live",
        "direct": f"tcp://{DEVICE_HOST}:{ctx.stream_port}",
    }


# ---------------------------------------------------------------------------
# 命令拼装
# ---------------------------------------------------------------------------


def _args_start(ctx: Ctx) -> list[str]:
    out = ["--mode", "videoout"]
    if ctx.force:
        out.append("--force")
    return out


def _args_plan(ctx: Ctx) -> list[str]:
    return ["--check", "--mode", "videoout"]


def _args_arm_only(ctx: Ctx) -> list[str]:
    return ["--arm-only", "--mode", "videoout"]


def _args_relay(ctx: Ctx) -> list[str]:
    return ["--port", str(ctx.stream_port),
            "--listen-url", obs_urls(ctx)["udp"]]


RNDIS_CMD = ("foo;ifconfig rndis0 down; sleep 1; ifconfig rndis0 up; "
             "sleep 1; ifconfig rndis0 192.168.60.2 netmask 255.255.255.0 up; true")

RESTORE_CMD = ("mount -o remount,rw /vendor; "
               "rm -f /vendor/n3mods.so /vendor/n3videoout.so; "
               "sync; ls -l /vendor/n3*.so 2>&1 | head -5; true")

PEEK_CMD = "netstat -lnt 2>/dev/null | grep 5571 || echo '(没有 5571 监听)'"


# ---------------------------------------------------------------------------
# 菜单项：tutorial 只有短提示，detail 进帮助页
# ---------------------------------------------------------------------------

ITEMS: list[Item] = [
    Item(
        id="envcheck", title="环境准备", kind="screen", target="env", group="开始",
        expect="6 项全绿就能开始",
        tutorial=["· 新机器先看这里：6 项前置检查。", "· 能自动修的会提示按键。"],
        detail=["检查：Python 64 位 / 设备端载荷 / ffmpeg / USB 驱动 / "
                "DJI Assistant / RNDIS 网卡。",
                "ffmpeg 缺失可以按 F 自动获取（winget 或便携版）。",
                "驱动绑定没法自动做：用 Zadig 给 MI_04 绑 libusb-win32（按 Z 打开下载页）。"],
    ),
    Item(
        id="env", title="环境自检", script="n3env.py", group="开始",
        expect="RESULT: PASS",
        tutorial=["· 查 Python 位宽、ffmpeg、设备端 .so。",],
        detail=["缺 ffmpeg 只影响中继，不影响 USB/root。",
                "缺 .so 会让『一键部署』以退出码 1 结束。"],
    ),
    Item(
        id="doctor", title="链路体检", script="doctor.py", group="开始",
        expect="0 FAIL",
        tutorial=["· 查 USB 枚举、驱动、接口 claim。"],
        detail=["枚举不到设备（退出码 2）时先跑这个。",
                "不做 PnP 查询，型号不符只记 WARN。"],
    ),
    Item(
        id="plan", title="只读预检", script="n3_start.py", args=_args_plan, group="开始",
        expect="打印出执行计划",
        tutorial=["· 只读现状，不改设备。", "· 末尾告诉你『将执行什么』。"],
        detail=["不动设备、不 remount、不 setprop；不主动起 4444。",
                "连不上设备时也会 exit 0（只给计划），别当成链路已通。"],
    ),
    Item(
        id="start", title="一键部署 + 布防", script="n3_start.py", args=_args_start,
        group="出流", long_running=True, expect="TCP 5571 在监听",
        tutorial=["· 传 mod → 装 /vendor → 重启 UI → 布防。",
                  "· 正常 30-60 秒，底部有计时。"],
        detail=["全程幂等：md5 相同跳过传输；UI 已带 mod 跳过重启。",
                "前置：图传在出图、DJI Assistant 2 已关闭。",
                "失败看退出码，帮助页有对照表。"],
    ),
    Item(
        id="relay", title="起中继", script="n3_relay.py", args=_args_relay,
        group="出流", long_running=True, expect="出现 in x.x Mbps",
        tutorial=["· 常驻进程，不会自己结束。",
                  "· 出流后自动跳到地址页，菜单变绿。",
                  "· X 停止。"],
        detail=["独占设备那一条单客户端连接，转成本地 MPEG-TS 给 OBS。",
                "显示 in xx.x Mbps 说明真的有帧；[FROZEN] 说明图传源断了。",
                "只跑一个中继；别用 OBS 直连设备。"],
    ),
    Item(
        id="obs", title="OBS 接入地址", kind="screen", target="obs", group="出流",
        expect="粘进 OBS 媒体源就能出画",
        tutorial=["· 地址、格式、硬解都在这里。", "· C 复制。"],
        detail=["强烈建议走这里的中继地址，不要直连设备（单客户端）。"],
    ),
    Item(
        id="shell", title="root 命令台", kind="screen", target="shell", group="诊断",
        expect="看到 uid=0 的返回",
        tutorial=["· 在眼镜上跑一条命令。", "! 4444 无认证，用完重启眼镜。"],
        detail=["常用：id / getprop test.applv.enable / pidof dji_glasses /",
                "netstat -lnt | grep 5571 / tail -20 /blackbox/glasses.log"],
    ),
    Item(
        id="peek", title="查端口 / 残留", script="gsh.py",
        args=lambda ctx: [PEEK_CMD], group="诊断", expect="只有 LISTEN",
        tutorial=["· 设备侧看 5571：有没有僵尸连接。"],
        detail=["必须用 netstat 而不是 connect：连一下就 close 会留下",
                "ESTABLISHED 僵尸客户端，把取流方堵死。",
                "正常只有 LISTEN；出现 ESTABLISHED 且本机没有中继 → 跑『只重布防』清掉。"],
    ),
    Item(
        id="netfix", title="配置网卡 IP", kind="local", group="急救",
        expect="顶部 RNDIS 变成 192.168.60.1",
        tutorial=["· 给 RNDIS 网卡配 192.168.60.1/24。", "· 会弹一次 UAC，点是。"],
        detail=["眼镜固定 192.168.60.2，PC 必须是 192.168.60.1/24。",
                "拔插 USB 后常变成『无 IP』或 169.254.x（APIPA），就是这里修。",
                "改 IP 必须管理员，所以会请求 UAC。配的是 persistent：",
                "拔插/重启后不用再配。还原：python -m n3tui --clear-ip \"<网卡名>\"。",
                "命令行等价：python -m n3tui --fix-net"],
    ),
    Item(
        id="rearm", title="急救：只重布防", script="n3_start.py", args=_args_arm_only,
        group="急救", long_running=True, expect="5571 重新在监听",
        tutorial=["· 不重传文件，只重启 UI + 布防。", "· 清僵尸连接/自愈用。"],
        detail=["停 UI → 删锁 → 单实例带 preload 起 UI → 布防。",
                "mod 的 worker 因 stale lock 退出后，只有重启 UI 能恢复。"],
    ),
    Item(
        id="rndis", title="急救：复位 RNDIS", script="run_rce.py",
        args=lambda ctx: ["--cmd", RNDIS_CMD, "--send", "--yes"], group="急救",
        expect="192.168.60.2 重新可达",
        tutorial=["· 设备侧 rndis0 重启并重设 60.2。", "! 会真发帧。"],
        detail=["退出码 3，或网卡在但连不通（USB 重插后『半死』）时用。"],
    ),
    Item(
        id="restore", title="恢复官方状态", kind="confirm", danger="RESTORE",
        script="gsh.py", args=lambda ctx: [RESTORE_CMD], group="急救",
        expect="/vendor 里不再有 n3*.so",
        tutorial=["· 删 /vendor 里的两个 .so。", "! 输入 RESTORE 才执行。"],
        detail=["其实重启眼镜就够了：/vendor 回只读，mod 不生效，4444 也消失。",
                "要彻底删才用这一项。"],
    ),
    Item(
        id="teach", title="帮助", kind="screen", target="teach", group="帮助",
        expect="",
        tutorial=["· 流水线、退出码、故障对照、网卡配置。", "· 长解释都在这里。"],
        detail=[],
    ),
    Item(
        id="selftest", title="离线自检", kind="local", group="帮助",
        expect="117 passed / 0 failed",
        tutorial=["· 跑 TUI 自己的回归测试，不碰设备。", "· 约 3 秒。"],
        detail=["17 组检查：内容/排版/渲染/探测/执行。不需要眼镜，也不需要 TTY。",
                "改坏了这里会红；失败时输出面板里能看到具体哪一项。"],
    ),
]

ITEMS_BY_ID: dict[str, Item] = {i.id: i for i in ITEMS}

GROUPS: list[tuple[str, list[str]]] = [
    ("开始", ["envcheck", "env", "doctor", "plan"]),
    ("出流", ["start", "relay", "obs"]),
    ("诊断", ["shell", "peek"]),
    ("急救", ["netfix", "rearm", "rndis", "restore"]),
    ("帮助", ["teach", "selftest"]),
]


MENU_ORDER: list[str] = [iid for _, ids in GROUPS for iid in ids]


# ---------------------------------------------------------------------------
# 精简版（lite）：拆掉会提权 / 会写设备的那部分，只保留「看」和「出流」
# ---------------------------------------------------------------------------
#
# 触发方式：设置环境变量 N3_LITE=1，或包目录里存在 `LITE` 文件（分发版自带）。
# 掉出菜单的项：一键部署/布防、只读预检（依赖 n3_start.py）、root 命令台、
# 查端口（gsh）、只重布防、复位 RNDIS（run_rce）、恢复官方状态（gsh）。
# 这些脚本也不会打进包里（见 release/build.py 的 N3_EXCLUDE）。

LITE_EXCLUDE = {"start", "plan", "shell", "peek", "rearm", "rndis", "restore"}


def is_lite() -> bool:
    import os
    from pathlib import Path

    if os.environ.get("N3_LITE", "").strip() in ("1", "true", "yes"):
        return True
    try:
        root = Path(__file__).resolve().parent.parent
        return (root / "LITE").is_file()
    except OSError:
        return False


def _apply_lite() -> None:
    if not is_lite():
        return
    keep = [i for i in ITEMS if i.id not in LITE_EXCLUDE]
    ITEMS[:] = keep
    ITEMS_BY_ID.clear()
    ITEMS_BY_ID.update({i.id: i for i in keep})
    groups: list[tuple[str, list[str]]] = []
    for name, ids in GROUPS:
        kept = [x for x in ids if x in ITEMS_BY_ID]
        if kept:
            groups.append((name, kept))
    GROUPS[:] = groups
    MENU_ORDER[:] = [iid for _, ids in groups for iid in ids]


_apply_lite()


# ---------------------------------------------------------------------------
# 帮助页章节
# ---------------------------------------------------------------------------


def chapters(ctx: Ctx) -> list[tuple[str, list[str]]]:
    """帮助页：所有长文字都在这里，可滚动。"""
    ch: list[tuple[str, list[str]]] = []

    ch.append(("1. 链路长什么样", PIPELINE + [
        "",
        "只做 B 模式：读眼镜已编码好的码流 → TCP 5571。不开第二个编码器，",
        "可与眼镜自己的录制共存。唯一前提：有实时图传。",
    ]))

    ch.append(("2. 动手前的清单", [f"[ ] {text}" for _, text, _ in CHECKLIST]))

    ch.append(("3. 退出码", [
        f"{code:<3} {meaning:<20} {advice}" for code, meaning, advice in EXIT_CODES
    ]))

    ch.append(("4. 故障对照", [
        f"{sym}\n     -> {fix}" for sym, fix in FAIL_TABLE
    ]))

    ch.append(("5. 配置网卡 IP", [
        "眼镜是 192.168.60.2，PC 的 RNDIS 网卡必须是 192.168.60.1/24。",
        "坏了的样子：状态条显示 169.254.x (APIPA) 或『无 IP』。",
        "",
        "做法（等价）：",
        "  · 按『配置网卡 IP』（会弹 UAC）",
        "  · python -m n3tui --fix-net",
        "  · 管理员 PowerShell：",
        "    netsh interface ipv4 set address name=\"<网卡名>\" source=static "
        "address=192.168.60.1 mask=255.255.255.0 store=persistent",
        "",
        "验证：python -m n3tui --probe 里 rndis_local_ip 变 true。",
    ]))

    ch.append(("6. 幂等与三个入口", [
        "全流程      n3_start.py             部署 + 布防",
        "只读预检    n3_start.py --check     只看不改",
        "只重布防    n3_start.py --arm-only  自愈用，不传文件",
        "",
        "跳过依据：md5 一致 / UI 已带 mod / 端口已监听 / marker 在。",
        "--force 忽略以上全部判断。",
    ]))

    ch.append(("7. 收工", [
        "1. X 停中继（别直接关窗口）",
        "2. 重启眼镜：/vendor 回只读、mod 失效、4444 消失",
        "3. 彻底删：按『恢复官方状态』",
        "",
        "4444 是无认证 root shell，同网段谁都能拿 root；用完务必重启眼镜。",
    ]))

    # 每项的详细说明
    lines: list[str] = []
    for i, iid in enumerate(MENU_ORDER, 1):
        item = ITEMS_BY_ID[iid]
        if not item.detail:
            continue
        lines.append(f"【{i} {item.title}】")
        lines += ["  " + x for x in item.detail]
        lines.append("")
    if lines:
        ch.append(("8. 每一项的细节", lines))

    return ch


HELP_KEYS: list[tuple[str, str]] = [
    ("Up/Dn", "选择"),
    ("Enter", "执行 / 进入"),
    ("O", "OBS 地址"),
    ("T", "帮助"),
    ("F", "--force"),
    ("X", "停止任务"),
    ("V", "切换输出视图"),
    ("C", "复制地址"),
    ("R", "重新探测"),
    ("PgUp/PgDn", "滚动"),
    ("Esc", "返回"),
    ("Q", "退出"),
]
