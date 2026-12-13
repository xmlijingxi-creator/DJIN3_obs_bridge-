# N3 B-Mini · DJI Goggles N3 → OBS（1080p 投屏 / 录制 / 虚拟摄像头）

把 DJI Goggles N3 的画面以 **1920×1080 H.264** 推到 Windows PC，**只服务 OBS**：
拉流、录制、虚拟摄像头都在 OBS 里完成。

只保留一条已验证可用的路线（**B / videoout**）：**不打开编码器，只读眼镜已编码的流**。

- 实测（2026-12-11，fw `01.00.0900`）：**1080p、40–60 fps、~15 Mbps、0 丢帧**
- **不需要关掉眼镜的录制**；但**必须有实时图传**（Air Unit 连着）
- 出流端口：**TCP 5571**（眼镜侧 `192.168.60.2`）

---

## 1. 原理

```
眼镜：app-liveview 管线（LCDC 写回 → vc8000e → 已编码 H.264 → zv900_app_liveview_chn）
        │ mod 在 /vendor 里，作为「只读读者」挂到这条已编码通道上
        ▼
      TCP 5571（单客户端，Annex-B H.264，自动补 SPS/PPS）
        │
PC：  n3_relay.py → udp://127.0.0.1:5000（MPEG-TS）
        ▼
      OBS 媒体源（硬解）→ 预览 / 录制 / 虚拟摄像头（OBS 右下角）
```

眼镜侧两个文件：`n3mods.so`（loader，LD_PRELOAD 进 `dji_glasses`）与 `n3videoout.so`（干活）。
来自 E420Z 项目（AGPL-3.0，见 `third_party/e420z/`）。

## 2. 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11 **x64**，Python **3.9+ 64 位** |
| 驱动 | 眼镜 `2ca3:0020` 的 **MI_04 绑 libusb-win32**（本目录 `tools/libusb0.dll` 即用它） |
| 软件 | **关掉 DJI Assistant 2**（它占用 MI_04，会报 claim `-5`）；装 **OBS Studio** 和 **ffmpeg** |
| 网络 | PC 网卡 `192.168.60.1/24` ↔ 眼镜 `192.168.60.2`（RNDIS，插上一般自动出现；没有就配，见 §4） |
| 图传 | **Air Unit 必须连着并出图**（没有图传时没有已编码流，拿不到帧） |

## 3. 快速开始

```powershell
cd <本仓库>\tools

# 1) 体检（枚举 / 网卡 / 4444 / 部署文件）
python n3_start.py --check

# 2) 一键部署 + 布防（默认 B）
python n3_start.py
#   期望结尾：[ok] TCP 5571 在监听

# 3) 起中继（常驻，别关）
python n3_relay.py
```

**OBS 里加媒体源**：来源 → `+` → **媒体源** → 取消「本地文件」→
输入 `udp://127.0.0.1:5000?pkt_size=1316` → 输入格式 `mpegts` → 勾**硬件解码** → 确定。

之后：

| 想做的事 | 在 OBS 里 |
|---|---|
| 预览 | 媒体源直接显示画面 |
| 录制 | 右下角「开始录制」（输出 mp4/mkv） |
| 当摄像头给微信/腾讯会议/Zoom | 右下角「**启动虚拟摄像头**」，会议软件选 `OBS Virtual Camera` |
| 改分辨率/帧率 | 设置 → 视频 → 输出（缩放）分辨率、常用 FPS（建议 1080p、30 或 60） |

> **不需要**再跑别的取流工具：OBS 的"预览 + 录制 + 虚拟摄像头"都从本地 UDP 取，
> 对设备来说只占**一个**客户端槽。

## 4. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| `--check` 报 **网卡未就绪** | 用**管理员** PowerShell 配 IP：`netsh interface ipv4 set address name="<网卡名>" static 192.168.60.1 255.255.255.0` |
| 退出码 **3**（网络/shell） | 眼镜重新插拔后 RNDIS 可能"半死"，脚本会自动复位一次；仍不行拔插 USB 或重启眼镜 |
| 退出码 **6**（5571 没起来） | 多半是旧 UI 里加载的还是别的 mod：加 `--force` 重跑；仍不行重启眼镜后再跑 |
| 端口在听但 **0 帧** | ①**图传没连/没出图**（最常见）②Air Unit **过热**自己断了图传（等 5–10 分钟、吹风） |
| OBS 黑屏 | 先起 `n3_relay.py` 再开 OBS；或右键媒体源「重新启动」 |
| OBS 卡/占内存 | 确认勾了**硬件解码**；缓冲 1 MB 左右；OBS 输出分辨率别超过 1080p |
| `--check` 说 `bootmode=1` | 眼镜是**充电启动模式**（屏幕不亮、UI 不启动）：**拔 USB → 长按电源开机 → UI 起来后再插线** |
| 5571 连不上（拒绝） | 没布防：`python n3_start.py`；或 UI 重启后通道丢了，重跑一次 |
| 没有声音 | 这条链本来就没有音频通道 |

### 4.1 残留 relay 进程（"连上但没数据"的头号原因）

出流端口只服务**一个**客户端。若之前开过 `n3_relay.py` 但窗口直接关掉、进程没退，
它会一直占着连接 → 新的取流方连得上却收不到数据。

```powershell
# 1) 设备侧：正常应只有 LISTEN，出现 ESTABLISHED 说明有客户端占着
python gsh.py "netstat -lnt | grep 5571"

# 2) PC 侧：找残留
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
  Where-Object { $_.CommandLine -match 'n3_relay' } |
  Select-Object ProcessId, CommandLine

# 3) 结束（把 <PID> 换成上一步的进程号）
Stop-Process -Id <PID> -Force
```

- 只跑**一个** `n3_relay.py`；OBS 里可以开多个媒体源（都读同一个本地 UDP）；
- 用完确认进程真的退出（Ctrl-C，别直接关窗口）。

## 5. 收工：恢复官方状态

```powershell
# 直接重启眼镜：/vendor 自动回到只读，UI 由 init 正常拉起（mod 文件还在但不生效）
# 想彻底删掉：
python gsh.py "mount -o remount,rw /vendor; rm -f /vendor/n3mods.so /vendor/n3videoout.so; sync"
# 然后重启眼镜一次
```

> ⚠️ 4444 是**无认证 root shell**，同网段任何人都能拿到 root。用完务必重启眼镜把它清掉。

## 6. 目录

```
tools/
  n3_start.py      一键：部署 mod → 重启 UI → 布防 → 等 5571（默认 B）
  n3_relay.py      5571 → udp://127.0.0.1:5000（MPEG-TS，给 OBS 媒体源）
  n3env.py         环境层（仓库定位 / ffmpeg 探测 / UTF-8 / 载荷定位）
  run_rce.py       blackbox RCE（起 4444 root shell）
  gsh.py           4444 上执行命令
  dji_usb.py       libusb-win32 直连（枚举 / MI_04）
  doctor.py        体检
  opendji_duml/    vendored DUML 实现（MIT）
  libusb0.dll      libusb-win32 x64
third_party/e420z/ payloads（n3mods.so / n3videoout.so）+ AGPL 许可
```

## 7. 许可

- 本仓库原创部分：MIT（`LICENSE`）
- 眼镜侧 mod（`n3mods.so` / `n3videoout.so`）来自 **E420Z**，**AGPL-3.0**，随附 `third_party/e420z/LICENSE` 与 `NOTICE`；
  分发/修改后对外提供需保留署名并同样开源
- `opendji_duml/`：OpenDJI（MIT）；`libusb0.dll`：libusb-win32（LGPL）
- 仅用于自有设备的互操作研究；固件改动与 root 有风险，自负其责
