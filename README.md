# n3-suite

**English** — A terminal console for **DJI Goggles N3 → OBS**. It reads the **already-encoded**
H.264 stream off the goggles over USB/RNDIS (`TCP 5571`) and hands it to OBS as
`udp://127.0.0.1:5000` (`mpegts`), so no second encoder is started. A pure-stdlib Python TUI
drives the upstream `n3-b-mini` tooling step by step (deploy mod → root shell → relay) and
prints a definite verdict for every step instead of a wall of logs.

- **Platform** — Windows x64 + 64-bit Python 3.10+. The UI also renders off-screen
  (`--snapshot`) on macOS/Linux, which is how layout changes get reviewed.
- **License** — AGPL-3.0-or-later. Redistributing a binary requires shipping the
  corresponding sources in `vendor/n3-b-mini/third_party/e420z/src/`; see [NOTICE](NOTICE).
- **Scope** — your own hardware only. The RCE → root → `/vendor` path described here is not
  for third-party devices and exposes an unauthenticated shell on the local link; read
  [SECURITY.md](SECURITY.md) before running anything.
- **Docs** — written in Chinese; code, CLI and commit messages are English.

---

DJI Goggles N3 → OBS 的终端控制台。**读眼镜已编码的码流**（不开第二个编码器），端口固定 **5571**。

```
眼镜 ──TCP 5571──▶ n3_relay.py ──ffmpeg copy──▶ udp://127.0.0.1:5000 ──▶ OBS(媒体源/mpegts)
        ▲
        └─ n3_start.py 部署 mod 并布防；n3tui 负责按顺序驱动它并给出结论
```

## 结构

```
n3tui/            终端界面（纯标准库）
  app.py  ui.py  content.py  probe.py  envcheck.py  netcfg.py  runner.py  store.py
vendor/n3-b-mini/ 设备端工具集（上游 MIT）
  tools/            dji_usb / n3env / doctor / n3_start / n3_relay / gsh / run_rce
  third_party/e420z/
    payloads/       n3mods.so  n3videoout.so
    src/            上面两个 .so 的对应源码（AGPL 要求）
devtools/          check_chain.py（端到端只读巡检）、usb_report.py（导出驱动状态）
docs/              tui.md（手册）、keymap-script.txt（按键脚本）、COMPLIANCE.md（合规对照）
release/           build.py / launcher.py（打包成免安装 zip）
```

## 快速开始

前置：Windows x64 + 64 位 Python 3.10+；眼镜插线并开 **PC/OTG**；关掉 DJI Assistant 2。
出流另需 ffmpeg 与连着出图的 Air Unit。

```powershell
python -m n3tui          # 或双击 run.bat
```

| 键 | 动作 | 判据 |
|---|---|---|
| `1` | 环境准备（6 项检查） | 6 项全绿 |
| `2` | 环境自检 | `RESULT: PASS` |
| `3` | 链路体检 | `0 FAIL` |
| `4` | 只读预检 | 打印计划 |
| `10` | 配置网卡 IP（UAC） | 顶部 `RNDIS` 变绿 |
| `5` | 一键部署 + 布防 | `TCP 5571 在监听` |
| `6` | 起中继 | `in xx.x Mbps` |
| `14` | 帮助 | — |

OBS：来源 → `+` → 媒体源 → 取消「本地文件」→ `udp://127.0.0.1:5000?pkt_size=1316`
→ 格式 `mpegts` → 勾硬件解码。

## 环境准备（菜单 1）

```
[ok]   Python 64 位   3.12 64-bit
[ok]   设备端载荷     n3mods.so + n3videoout.so
[warn] ffmpeg         没找到（只有中继需要）
[ok]   USB / 驱动     5 个节点，MI_04 可 claim
[ok]   DJI Assistant  没在运行
[ok]   RNDIS 网卡     192.168.60.1 已配
```

`R` 重查 · `F` 下 ffmpeg（约 197 MB，装到 `vendor/`，不改系统）· `B` 重绑驱动（UAC）·
`I` 启动 inf-wizard · `D` 下载页 · `Z` Zadig。

**驱动只装一次**（没有可复用的包时）：

```
1) D 打开下载页，下 libusb-win32-bin-1.2.6.0.zip（约 1 MB）
2) inf-wizard.exe 放到 vendor\libusb-win32\
3) I 启动它 → 0x2CA3 / 0x0020 / Interface 3~7 → Install
4) R 复查；之后按 B 就能自动重绑
```

绑对的样子：`MI_00=usbrndis6`、`MI_02=USBSTOR`、`MI_03~07=libusb0_device`。
驱动没法全自动装（要写注册表、装内核服务）；`B` 只复用系统里已有的、微软签名的包。

## 打包（免安装）

```powershell
python release\build.py                        # 完整版 zip
$env:N3_LITE="1"; python release\build.py      # 精简版 zip
```

| 产物 | 内容 |
|---|---|
| `n3-suite-portable.zip` | 全部功能：部署布防、root 命令台、急救 |
| `n3-suite-lite-portable.zip` | 只留看链路 + 出流；不含 `n3_start`/`gsh`/`run_rce`/`opendji_duml` |

精简版**不能布防**（5571 要先用完整版布防一次）。包内首次运行解包到 exe 同目录
`data\<版本>\`。⚠️ 单文件 exe 有坑（`%TEMP%` 不可写或用户名非 ASCII 时启动即失败），
详见 [release/README.md](release/README.md)。

## 迁移到新电脑

目录拷过去就能跑（无写死路径）。新机器要准备：

| # | 准备 | 不做的后果 |
|---|---|---|
| 1 | Python 3.10+ **64 位** | 32 位直接拒绝 |
| 2 | MI_04 绑 libusb-win32 | 枚举不到设备（退出码 2） |
| 3 | 关掉 DJI Assistant 2 | 占用 MI_04，claim `-5` |
| 4 | 配 192.168.60.1/24 | 网络/shell 起不来（退出码 3） |
| 5 | ffmpeg（仅中继） | 中继退出码 4 |

一次看完：按 `1`。不需要迁移：`.state/`、`logs/`（自建）、眼镜上的 mod（在设备里）。

## 许可

**整体 AGPL-3.0**（见 [LICENSE](LICENSE)）。因为分发了 E420Z 的设备端 `.so`，
其对应源码在 `vendor/n3-b-mini/third_party/e420z/src/`。

署名（AGPL §7）：基于 **E420Z / N3 ROOT** — <https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP>，
分发须保留该署名与链接。

第三方各自保留许可（均与 AGPL 兼容）：`n3-b-mini` MIT · `opendji_duml` MIT ·
`libusb0.dll` LGPL-3.0（见 `licenses/`）· 设备端 mod 与 natartos AGPL-3.0 · Khronos OMX 头。
清单见 [NOTICE](NOTICE)，义务对照见 [docs/COMPLIANCE.md](docs/COMPLIANCE.md)。

## 开发

```powershell
python -m n3tui --probe                  # 只读探测，打印 JSON（不碰设备）
python -m n3tui --diag                   # 控制台能力诊断
python -m n3tui --snapshot out --size 120x30   # 离屏渲染各屏，验证排版
```

仓库当前**不含自动化测试**：上面三条离屏命令是唯一可复现的回归手段，
改动界面后至少跑一遍 `--snapshot` 并肉眼比对 `out/` 里的文本。

`vendor/n3-b-mini/` 保持原样（升级整目录替换）；`e420z/src/` 不能删。
约定见 [CONTRIBUTING.md](CONTRIBUTING.md)，风险见 [SECURITY.md](SECURITY.md)。

仅用于**你自己拥有的**设备。改 `/vendor`、root、RCE 都有风险，且可能受反规避条款约束。
