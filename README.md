# n3-suite · DJI Goggles N3 → OBS（统一控制台 + 设备工具集）

一个仓库，两套代码：

- **`n3tui/`** —— 终端界面（本项目原创）：把下面那套脚本按正确顺序编排起来，带教学与自查，
  最后给出 OBS 能直接粘的地址。
- **`vendor/n3-b-mini/`** —— 设备端工具集（vendored，原样保留）：DUML/USB 访问、blackbox RCE、
  root shell、部署/布防、中继等真正的脏活。

```
眼镜（已编码 H.264） --TCP 5571--> n3_relay.py --ffmpeg copy--> udp://127.0.0.1:5000 --> OBS
                          ↑
                    n3_start.py 负责把 mod 装上并布防
                          ↑
                    n3tui 负责按顺序驱动上面这些，并告诉你每一步为什么
```

只做一条路线：**读眼镜已经编码好的码流**（不开第二个编码器），端口固定 **5571**。

---

## 目录

```
n3-suite/
  run.bat                  双击启动 TUI
  selftest.py              离线回归测试（188 项，不需要设备）
  n3tui/                   终端界面（纯标准库，12 个模块）
  devtools/
    check_chain.py         端到端只读巡检（走真实执行通道）
    usb_report.py          导出本机 USB 驱动状态（两台机器对比用）
  docs/keys.txt            按键脚本样例
  docs/tui.md              TUI 详细手册（界面/快捷键/排障/渲染说明）
  vendor/n3-b-mini/        设备端工具集（上游：见其 README / NOTICE）
    tools/                 脚本 + libusb0.dll + opendji_duml/
    third_party/e420z/
      payloads/            设备端 .so（n3mods.so / n3videoout.so）
      src/                 ← 这两个 .so 的对应源码（AGPL 要求）
  release/                 打包成免安装 zip（build.py / launcher.py）
  LICENSE                   AGPL-3.0（仓库整体）
  NOTICE                    署名要求 + 第三方组件清单（务必先读）
  SECURITY.md               风险与报告方式（先读）
  CONTRIBUTING.md           提交约定
```

## 快速开始

前置：Windows 10/11 **x64** + **64 位 Python 3.9+**；眼镜用数据线连上并开 **PC/OTG 模式**；
`DJI Assistant 2` 必须关掉。想要出流还需要 **ffmpeg**，以及 **Air Unit 连着并出图**。

```powershell
cd n3-suite
python -m n3tui            # 或者双击 run.bat
```

进去以后按数字键就行：

| 键 | 做什么 | 成功判据 |
|---|---|---|
| `1` | **环境准备**（6 项前置检查，新机器先看这里） | 6 项全绿 |
| `2` | 环境自检（Python / ffmpeg / 载荷） | `RESULT: PASS` |
| `3` | 链路体检（USB / 驱动 / 接口 claim） | `0 FAIL` |
| `4` | 只读预检（不改设备，只打印计划） | 打印出计划 |
| `10` | 配置网卡 IP（只在 RNDIS 不是 192.168.60.1 时需要） | 顶部 `RNDIS` 变绿 |
| `5` | 一键部署 + 布防 | `TCP 5571 在监听` |
| `6` | 起中继 → 自动跳到地址页 | `in xx.x Mbps` |
| `14` | 帮助（长解释都在这里） | — |
| `15` | 离线自检（跑 `selftest.py`） | `169 passed / 0 failed` |

**OBS**：来源 → `+` → 媒体源 → 取消「本地文件」→ 粘 `udp://127.0.0.1:5000?pkt_size=1316`
→ 格式 `mpegts` → 勾「硬件解码」。

详细说明（渲染方式、窗口自适应、故障对照、退出码、为什么这么设计）见 **[docs/tui.md](docs/tui.md)**。

### 环境准备（菜单 1）

新机器上第一件事就是按 `1`。它逐项检查并在屏幕上给出结论：

```
[ok]   Python 64 位   3.12.10 64-bit
[ok]   设备端载荷     n3mods.so + n3videoout.so 就位
[warn] ffmpeg         没找到（只有中继需要）
        -> 按 F 自动获取（下载便携版到 vendor/，不改系统）
[ok]   USB / 驱动     5 个节点，MI_04 可 claim
[ok]   DJI Assistant  没在运行
[ok]   RNDIS 网卡     192.168.60.1 已配
```

| 键 | 作用 |
|---|---|
| `R` | 重新检查 |
| `F` | **自动获取 ffmpeg**：下载便携版（约 197 MB）到 `vendor/n3-b-mini/third_party/ffmpeg/bin`，n3env 会自动探测到；**不改系统、不需要管理员**。也可 `python fetch_ffmpeg.py`（加 `--dry-run` 只解析地址，`--winget` 才走 winget） |
| `B` | **重绑驱动**：机器上已有 libusb-win32 驱动包时，用 `pnputil` 重新应用到 MI_03~MI_07（会弹 UAC） |
| `I` | **启动 inf-wizard.exe**：需自己放到 `vendor\libusb-win32\` 或 exe 同目录（仓库不携带） |
| `D` | 打开 libusb-win32 下载页（要 `bin` 包，含 `inf-wizard.exe`） |
| `Z` | 打开 Zadig 下载页 |

驱动没绑好时，屏上会直接给出四步（很短，就在结论下面）：

```
驱动只装一次：
  1) D 键打开下载页，下 libusb-win32-bin-1.2.6.0.zip（约 1 MB）
  2) 解压出的 inf-wizard.exe 放到 vendor\libusb-win32\
  3) 按 I 启动它 -> 选 0x2CA3 / 0x0020 / Interface 3~7 -> Install
  4) 按 R 复查，5 项全绿即可；绑过一次，以后按 B 就能自动重绑
```

**驱动为什么不能自动绑**：给复合设备的某个 interface 换驱动属于设备管理器层面的操作，
没有可脚本化的官方接口（`pnputil` 只能把驱动包装进系统，不能绑到指定 interface）。
所以这一步只做**精确诊断**：看是否有 5 个 `2ca3:0020` 节点、以及 MI_04 能否 claim 成功。
不成功就用 [Zadig](https://zadig.akeo.ie/)：`Options → List All Devices` → 选 **MI_04** →
`Install driver`。

#### 插着眼镜却报「无驱动」时

眼镜是个**复合设备**，Windows 上会拆成 8 个节点；正确的绑定长这样（本机实测）：

| 注册表里的设备 | Service | 含义 |
|---|---|---|
| `VID_2CA3&PID_0020` | `usbccgp` | 复合设备父节点（正常，不用管） |
| `…&MI_00` | `usbrndis6` | RNDIS 网卡（正常，不要动） |
| `…&MI_02` | `USBSTOR` | 存储（正常，不要动） |
| `…&MI_03` … `…&MI_07` | **`libusb0_device`** | **就是要绑的这 5 个** |

所以「无驱动」= MI_03~MI_07 里至少有一个不是 `libusb0_device`（常见是 `USBSTOR`/`usbccgp`/`MTP`/`WinUSB`）。
三种状态和对应动作：

| 现象 | 判定 | 怎么做 |
|---|---|---|
| `libusb0 枚举不到设备（0 个节点）`，注册表里也没有 2ca3:0020 | 线/模式问题 | 换根**数据线**（不是充电线）；眼镜里开『设置 → 关于 → OTG 有线连接』；拔插一次 |
| 枚举 0 个节点，但注册表记录 MI_xx 是别的驱动 | **没绑驱动** | 按下面的 Zadig 步骤 |
| 枚举到 5 个节点，但 `MI_04 不能 claim` | 被占用 | 关掉 **DJI Assistant 2**（它独占 MI_04）；仍不行拔插 USB |

**Zadig 绑定步骤**：

1. 插好眼镜、开 PC/OTG、**关掉 DJI Assistant 2**
2. 打开 Zadig → 勾上 `Options → List All Devices`
   （不勾的话只显示"没有驱动"的设备，已被别的驱动占用的接口会**被隐藏**）
3. 再确认 `Options → Ignore Hubs or Composite Parents` 是**取消勾选**状态
   （勾上会只显示父节点 `USB Composite Device`，看不到各个接口）
4. **条目名不是 `MI_04`**，而是设备描述后面带 `(Interface 3)` … `(Interface 7)`；
   五个条目的 USB ID 全是 `2CA3 0020`（看不出区别），要认后面的 Interface 号
5. 右侧驱动选 **libusb-win32**，点 `Replace Driver`
6. 接口 3~7 各做一次；`(Interface 0)` 是网卡、`(Interface 2)` 是存储，**不要动**
7. 回 TUI 按 `1` → `R` 重查；或命令行验证（会列出每个接口的硬件 ID）：

```powershell
python -m n3tui --diag
# USB 驱动绑定
#        MI_00    usbrndis6        USB\VID_2CA3&PID_0020&MI_00
#        MI_02    USBSTOR          USB\VID_2CA3&PID_0020&MI_02
#  OK    MI_03    libusb0_device   USB\VID_2CA3&PID_0020&MI_03
#  …
```

> **Zadig 里还是找不到？** 先确认 `--diag` 的「USB 驱动绑定」里有 MI_03~MI_07 这几行：
> 有 → 说明接口存在，是 Zadig 的显示过滤问题（回到第 2、3 步）；
> 只看到 MI_00/MI_02 或什么都没有 → 眼镜没进 PC/OTG 模式，或线是充电线。
> 仍然不行可以换用 libusb-win32 自带的 `inf-wizard.exe`（按 VID/PID/接口逐个生成并安装）。
>
> 绑错了想还原：设备管理器里右键该接口 → 卸载设备 → 勾「删除驱动程序」→ 扫描硬件改动。

#### inf-wizard 是随包提供的吗？

**不是。** 仓库和 exe 里**只有 `libusb0.dll`**（76 KB，用户态 DLL，rt181 调它），不含：

| 没带的东西 | 为什么 |
|---|---|
| `inf-wizard.exe` / `zadig.exe` | 是"安装驱动"的工具，会写注册表、装内核服务 |
| `libusb0_device.sys` / `*.inf` / `*.cat` | 内核驱动包，还分 32/64 位；打进仓库就成了"随包分发驱动" |

想用 `inf-wizard.exe` 的话：下载 libusb-win32 的二进制包，把 `inf-wizard.exe` 放到
**`vendor\libusb-win32\`** 或 **exe 同目录**，然后在「环境准备」屏按 **`I`** 直接启动它
（也会认 `zadig.exe`、`%LOCALAPPDATA%\libusb-win32\`、你的下载目录）。

用它的好处：列表是按 `设备名 / VID / PID / 接口号` 平铺的，直接选 `0x2CA3 / 0x0020 / Interface 4`，
不用猜 Zadig 里哪个 `(Interface N)` 是哪个。

#### 能不能让程序自己绑？

**一半能。** 取决于这台机器上有没有可复用的驱动包：

| 情况 | 程序能做 | 怎么触发 |
|---|---|---|
| 这台机器**装过**（`%SystemRoot%\INF` 里有覆盖 `VID_2CA3&PID_0020&MI_0x` 的 `oem*.inf`，如本机 `oem29.inf`） | ✅ 用 `pnputil /add-driver <inf> /install` + `/scan-devices` 重新绑定，自动弹 UAC | 环境准备屏按 `B`，或 `python -m n3tui --bind-driver` |
| **全新机器**，从没装过 | ❌ 需要先把驱动包弄进来（Zadig 装一次），之后就能用上面的自动化 | 按 `Z` 打开 Zadig |

**为什么不做"一键静默安装内核驱动"**：全新机器上必须引入 `libusb0_device.sys` + 配套签名 INF
（约 1~2 MB），并且要写注册表、装 Win32 服务——这属于安装内核驱动，静默做风险太大，
也绕过了系统对驱动签名的把关。本项目的原则是：**能自动的不问，需要装驱动的必须你点头**。
`--bind-driver` 也只复用系统里已有的、微软 WHQL 签名的包，不下载、不引入新二进制。

先看会执行什么（不动系统）：

```powershell
python -m n3tui --bind-driver --dry-run
# [driver] 找到 1 个候选：oem29.inf
# [driver] --dry-run：将执行
#     pnputil /add-driver C:\Windows\INF\oem29.inf /install
#     pnputil /scan-devices
```

## 不需要设备也能跑

| 能力 | 需要 vendor 里的脚本 | 需要眼镜 |
|---|---|---|
| 界面 / 菜单 / 帮助 / 快捷键 | 否 | 否 |
| `--probe` / `--diag` / `--snapshot` / `--script` | 否 | 否 |
| `--dry-run` 演练全流程 | 否 | 否 |
| `python selftest.py` | 缺则自动 SKIP | 否 |
| 部署 / 布防 / 中继 / root 命令台 | **是** | **是** |

```powershell
python selftest.py                 # 188 项，约 8 秒
python -m n3tui --dry-run           # 不碰设备，把界面和流程走一遍
python -m n3tui --diag              # 控制台诊断（渲染模式 / 尺寸 / 字体）
```

## 底层脚本（想直接用也可以）

`vendor/n3-b-mini/tools/` 是完整可用的命令行工具集，不依赖本 TUI：

```powershell
cd vendor\n3-b-mini\tools
python doctor.py                    # 体检
python n3_start.py                  # 部署 + 布防
python n3_relay.py                  # 中继 → udp://127.0.0.1:5000
```

参数、退出码、坑位说明见 `vendor/n3-b-mini/README.md` 与 `vendor/n3-b-mini/tools/README.md`。

## 许可

**本仓库整体按 [AGPL-3.0](LICENSE) 发布。** 原因：仓库分发 E420Z 的设备端 mod 二进制
（`n3mods.so` / `n3videoout.so`），AGPL 要求组合作品同许可并提供对应源码——源码已经
一并放在 `vendor/n3-b-mini/third_party/e420z/src/`：

| 二进制 | 对应源码 |
|---|---|
| `n3mods.so`（modloader） | `third_party/e420z/src/modloader/n3mods.c` |
| `n3videoout.so`（只读已编码流） | `third_party/e420z/src/mods/h264/videoout.c` + `include/OMX_*.h` |

所以分发（含提供下载、或作为网络服务提供）时：保留 `LICENSE` 与 `NOTICE`、整体继续用
AGPL-3.0、并提供你自己的修改源码。

**必须署名**（AGPL-3.0 §7，来自上游 NOTICE）：本项目基于 **E420Z / N3 ROOT** —
<https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP>。请在你的 README / 文档 /
关于页保留这条署名和链接。

第三方组件保留各自许可（都与 AGPL-3.0 兼容）：

| 部分 | 许可 |
|---|---|
| `vendor/n3-b-mini/` | MIT（见其 `LICENSE` / `NOTICE`，上游未改动） |
| `vendor/n3-b-mini/tools/opendji_duml/` | MIT（OpenDJI） |
| `vendor/n3-b-mini/tools/libusb0.dll` | libusb-win32，LGPL |
| `vendor/n3-b-mini/third_party/e420z/` | **AGPL-3.0**（E420Z / N3 ROOT，源码见 `src/`） |
| natartos（mod 加载器框架） | AGPL-3.0（`e420z/licenses/`） |

完整清单与义务见 [NOTICE](NOTICE)，逐项对照见 **[docs/COMPLIANCE.md](docs/COMPLIANCE.md)**。

## 迁移到另一台电脑

整个目录（或 `git clone` 下来的仓库）**拷过去就能跑**，没有任何写死的路径。
实测：换到含空格和中文的路径后，`--probe` / `selftest` / `run.bat` 全部正常。

代码之外，新机器需要准备这几样（按"最容易忘"排序）：

| # | 要准备 | 不做的后果 | 怎么查 |
|---|---|---|---|
| 1 | **Python 3.10+ 64 位** | 32 位直接拒绝；`libusb0.dll` 调不动 | `python -c "import sys;print(sys.maxsize>2**32)"` |
| 2 | **给 MI_04 绑 libusb-win32 驱动** | 枚举不到设备（退出码 2） | 菜单 `1 环境准备`（按 `Z` 打开 Zadig） |
| 3 | 关掉 **DJI Assistant 2** | 它占 MI_04，claim 失败 `-5` | 同上（检查项 5） |
| 4 | 配 **192.168.60.1/24** | 网络/shell 起不来（退出码 3） | 菜单 `10 配置网卡 IP` |
| 5 | 装 **ffmpeg**（仅中继要） | 中继起不来（退出码 4）；部署/布防不受影响 | 菜单 `1 环境准备`（按 `F` 自动获取） |

**这 5 项一次看完**：按 `1`，6 个检查项各自给出结论和下一步，见上面「环境准备」一节。

> 仓库自带 `libusb0.dll`（x64），但**驱动绑定是每台机器各自的**：
> 新电脑上如果 `2 链路体检` 说找不到设备，就是 MI_04 还没绑 libusb-win32。
> `vendor/n3-b-mini/README.md` 有说明。

不需要迁移的东西：`.state/`、`logs/`（本机运行痕迹，会自动重建）、眼镜上的 mod（在设备里）。

## 打包（免安装 Python）

```powershell
python release\build.py                    # 产出 release\dist\n3-suite-portable.zip
$env:N3_ONEFILE="1"; python release\build.py   # 额外产出单文件 exe
```

**正式产物是 `n3-suite-portable.zip`（约 21 MB）**：解压 → 双击 `n3-suite.exe` 或 `启动.bat`，
目标机器**不需要装 Python**。它内置 embeddable Python 3.12 + 全部代码，首次运行解包到
exe 同目录的 `data\<版本>\`（不可写时退到 `%N3_SUITE_HOME%` / `%LOCALAPPDATA%` / `%TEMP%`）。

> **单文件 exe 有坑**：PyInstaller 的 `onefile` 启动时要先把自己解包到临时目录，这一步在
> Python 代码之前，失败时只会闪一下或报 `Could not create temporary directory!`
> —— `%TEMP%` 不可写、或用户名是中文（temp 路径含非 ASCII）都会踩到。
> 所以正式分发用 portable（onedir），它没有启动期解包。详见
> **[release/README.md](release/README.md)**。

包里没有 ffmpeg（约 197 MB，进 TUI 后按 `F` 按需下载），也没有驱动（libusb-win32 需在
设备管理器/Zadig 里绑 —— 见上面「环境准备」）。

## 两种分发

| 版本 | 含什么 | 适合谁 |
|---|---|---|
| **完整版**（源码仓库 / `n3-suite-portable.zip`） | 全部功能：部署布防、root 命令台、急救 | 自己的机器，能对设备做写操作 |
| **精简版**（`n3-suite-lite-portable.zip`） | 只保留**看链路 + 出流**：环境准备、环境自检、链路体检、起中继、OBS 地址、配置网卡、帮助、离线自检 | 公开分发、或只想要 OBS 画面的人 |

精简版是**真拆掉**，不是只藏菜单：

- 打包时**不含** `n3_start.py`（部署布防，走 RCE 写 `/vendor`）、`gsh.py`（4444 root shell）、
  `run_rce.py` 与 `opendji_duml/`（blackbox RCE 实现）；
- 菜单/`ITEMS` 同步过滤（15 项 → 8 项），`probe` 也不再要求这些脚本存在；
- 包根有 `LITE` 标记，TUI 启动即进精简模式（也可用 `N3_LITE=1` 手动触发）。

```powershell
python release\build.py                          # 完整版 zip
$env:N3_LITE="1"; python release\build.py        # 精简版 zip（另存为 *-lite-portable.zip）
```

> 精简版**不能布防**：`TCP 5571` 得先用完整版布防过一次（布防结果在设备里，重启眼镜才消失）。
> 这也是为什么精简版仍带设备端 mod 的**源码**——上游 AGPL 义务不因为拆功能而消失。

## 开发

```powershell
python selftest.py -v       # 188 项，约 8 秒，不需要设备
```

改动前跑一遍；CI（`.github/workflows/selftest.yml`）在 Windows 上也会跑同样的命令。

`vendor/n3-b-mini/` 请保持原样（含它自己的 LICENSE/NOTICE），升级时整目录替换即可。
提交约定见 [CONTRIBUTING.md](CONTRIBUTING.md)，风险与报告方式见 [SECURITY.md](SECURITY.md)。

## 免责声明

只用于**你自己拥有的设备**的互操作研究。改 `/vendor`、起 root shell、跑 RCE 都有风险；
4444 是无认证 root shell，同网段任何人都能拿到 root —— 用完请重启眼镜。
