# 合规对照

整体 AGPL-3.0（因为分发 E420Z 设备端 `.so`）。不是法律意见。

## 许可与源码

| 义务 | 在哪 |
|---|---|
| 许可全文 + 版权声明 | `LICENSE`（含 `Copyright (C) 2026 n3-suite contributors`） |
| 二进制的对应源码 | `vendor/n3-b-mini/third_party/e420z/src/`（`n3mods.c`、`videoout.c`、OMX 头） |
| 打包也带源码 | `release/build.py` 的 INCLUDE；`release/dist/*.zip` 内已验证 |
| 逐文件标识 | 自有 `.py` 带 `SPDX-License-Identifier: AGPL-3.0-or-later` |
| 网络服务同样适用（§13） | `NOTICE` |

自查：按 `release/build.py` 的 `INCLUDE` 逐项确认「对应源码 / `LICENSE` / `NOTICE` / `licenses/`」
是否都进了包；这三样任何一样缺失都不构成合规分发。

## 署名（AGPL §7）

保留上游 `NOTICE`；根 `NOTICE`、`README`、`LICENSE` 都写明
**E420Z / N3 ROOT** 与 <https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP>。

## 第三方

| 组件 | 许可 | 文本 |
|---|---|---|
| n3-b-mini | MIT | `vendor/n3-b-mini/LICENSE` |
| opendji_duml | MIT | `.../tools/opendji_duml/LICENSE-OpenDJI.txt` |
| libusb0.dll | LGPL-3.0 | `licenses/libusb-win32-LGPL-3.0.txt` |
| E420Z mod / natartos | AGPL-3.0 | `.../e420z/LICENSE`、`src/licenses/` |
| Khronos OMX 头 | Khronos | 各 `OMX_*.h` 文件头 |

LGPL：ctypes 动态加载、可替换同名 DLL、源码见 SourceForge 上游（`licenses/README.md`）。

## 数据

本机用户名/主机名/绝对路径：无。`.state/`、`logs/`、`crash-*.log`、
`docs/usb-driver-*.md`、`release/build|dist/` 均被 `.gitignore` 挡掉。

## 法律（需自行判断）

仓库含对**自有设备**提权的链路（RCE → root → 写 `/vendor`）。反规避条款
（DMCA §1201、EU 2009/24/EC §6）与厂商 ToS 在不同辖区要求不同。发布时保留
「仅限自有设备的互操作研究」表述，不附带任何 DJI 固件或密钥。

## 发布前

```powershell
git ls-files | Measure-Object                                  # 无生成物混入
git ls-files -- 'vendor/n3-b-mini/third_party/e420z/src/*'      # 对应源码在
git ls-files -- 'LICENSE' 'NOTICE' 'licenses/*'                 # 许可与署名在
```
