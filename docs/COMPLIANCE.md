# 合规清单（公开发布前逐项对照）

本仓库整体 **AGPL-3.0**，因为它**分发了 E420Z 的设备端 mod 二进制**。下面是每条义务、
对应证据，以及新增/修改时要注意的地方。

> 这不是法律意见。分发前请按你所在司法辖区的法律自行判断，尤其是第 6 条（反规避）。

## 1. 许可与源码可得（AGPL-3.0 §1–§6、§13）

| 义务 | 满足方式 | 位置 |
|---|---|---|
| 提供完整许可文本 | AGPL-3.0 全文 | `LICENSE` |
| 声明版权与"如何应用" | 文件头：`Copyright (C) 2026 n3-suite contributors` + 标准三行声明 | `LICENSE` 开头 |
| 分发二进制时提供**对应源码** | `n3mods.so` / `n3videoout.so` 的源码随仓库 | `vendor/n3-b-mini/third_party/e420z/src/` |
| 打包产物也带源码 | payload 会包含 `third_party/e420z/src`（只排除 ffmpeg） | `release/build.py` |
| 逐文件许可标识 | 19 个自有 `.py` 都带 `SPDX-License-Identifier: AGPL-3.0-or-later` | `n3tui/`、`selftest.py`、`devtools/`、`release/` |
| 网络服务也要给源码（§13） | `NOTICE` 明确写了"作为网络服务提供时同样适用" | `NOTICE` |

**回归保护**：`selftest.py` 的 `test_license_compliance` 会检查源码是否还在、LICENSE 是否
仍是 AGPL、NOTICE 是否含署名链接——有人"顺手清理"就会红。

## 2. 署名（AGPL-3.0 §7 附加条款，来自上游）

| 义务 | 满足方式 |
|---|---|
| 保留上游 NOTICE | `vendor/n3-b-mini/third_party/e420z/NOTICE`、`.../src/NOTICE` 原样保留 |
| 明确署名 + 链接 | 根 `NOTICE`、`README.md` 许可段、`LICENSE` 头部都写了 **E420Z / N3 ROOT** 与 <https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP> |
| 你的二次分发 | 必须同样保留；README/关于页推荐再写一次 |

## 3. 第三方许可（都与 AGPL-3.0 兼容）

| 组件 | 许可 | 文本 | 义务 |
|---|---|---|---|
| n3-b-mini（vendored） | MIT | `vendor/n3-b-mini/LICENSE` | 保留版权与许可声明 |
| OpenDJI / opendji_duml | MIT | `tools/opendji_duml/LICENSE-OpenDJI.txt` | 同上 |
| libusb-win32 `libusb0.dll` | LGPL-3.0 | `licenses/libusb-win32-LGPL-3.0.txt` | 动态链接、**可替换**、提供源码获取途径（见 `licenses/README.md`） |
| E420Z mod + 源码 | AGPL-3.0 | `e420z/LICENSE`、`e420z/src/LICENSE` | 同 §1 |
| natartos 框架 | AGPL-3.0 | `e420z/src/licenses/NATARTOS-AGPL-3.0.txt` | 同 §1 |
| Khronos OMX 头 | Khronos（MIT 式） | 声明保留在 `OMX_*.h` 文件头 | 不删文件头注释 |
| Python（仅打包产物） | PSF-2.0 | 随 embeddable 包 | 打包时自带 LICENSE.txt |

MIT 与 AGPL-3.0 兼容（MIT 部分可被整体 AGPL 覆盖，同时保留 MIT 声明）；LGPL 与 AGPL 兼容
（动态链接 + 可替换）。

## 4. 商标与免责

| 项 | 位置 |
|---|---|
| DJI / Goggles / O4 商标声明"无隶属关系" | `NOTICE`、`README.md` 底部 |
| 风险自负、可能失去保修 | `NOTICE`、`SECURITY.md`、`README.md` |
| 不用于他人设备 | `SECURITY.md`「使用建议」 |

## 5. 个人数据 / 隐私

| 检查 | 结果 |
|---|---|
| 仓库里有没有本机用户名、主机名、绝对路径 | 无（已扫 108 个跟踪文件） |
| 生成物（`.state/`、`logs/`、`crash-*.log`、`docs/usb-driver-*.md`） | 全部 `.gitignore` |
| 提交历史里有没有误提交 | 尚未产生任何 commit，首次提交即干净 |
| 用户抓的包/日志 | 不进仓库；`SECURITY.md` 提醒 issue 里要脱敏 |

## 6. 法律风险（不是许可问题，但公开发布前必须知道）

本仓库包含**对自有设备提权**的工具链（blackbox RCE → root shell、往 `/vendor` 装 mod）。
不同辖区风险不同：

- **反规避（如美国 DMCA §1201、EU 指令 2009/24/EC §6）**：绕过技术保护措施在部分辖区受限，
  即便目的是互操作研究。
- **厂商条款**：可能违反 DJI 的服务条款/保修条款（不违反版权法，但属于合同问题）。
- **出口/制裁**：一般消费级工具，通常不涉及出口管制，但请自行确认。
- **建议**：README/NOTICE 里保持"仅用于**你自己拥有的**设备的互操作研究"这一表述；
  不要提供绕过设备鉴权后**侵犯他人**的方案；不要在仓库里附带任何 DJI 固件或密钥。

## 7. 发布前 checklist

```powershell
python selftest.py -v              # 必须全绿（含 test_license_compliance）
git ls-files | Measure-Object      # 确认没有生成物混进来
```

- [ ] `LICENSE`/`NOTICE`/`licenses/` 都在
- [ ] `third_party/e420z/src/` 完整（含 `videoout.c`、`n3mods.c`、OMX 头）
- [ ] 打包 zip 里也带 `e420z/src`（`python release\build.py` 后检查）
- [ ] README 里有 E420Z 署名与链接
- [ ] 没有本机路径/用户名/日志
