# 设备端 mod 源码（AGPL-3.0 对应源码）

本目录是随仓库分发的两个设备端二进制**对应的源码**，满足 AGPL-3.0 的源码可得要求：

| 二进制 | 对应源码 |
|---|---|
| `../payloads/n3mods.so` | `modloader/n3mods.c`（+ `modloader/*.py` 构建脚本） |
| `../payloads/n3videoout.so` | `mods/h264/videoout.c`（+ `mods/h264/include/OMX_*.h`） |

来源：**E420Z / N3 ROOT** — <https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP>
许可：AGPL-3.0（本目录 `LICENSE` 与仓库根 `LICENSE` 同一份文本；上游 `NOTICE` 的署名要求见仓库根 `NOTICE`）

## 目录

```
src/
  modloader/   n3mods 加载器：n3mods.c + build.py / build_n3mods.py
  mods/h264/   videoout.c 及同目录其它 .c 与 OMX 头文件（**不含 .so 产物**）
  sdk/         natartos 的公共头 natartos_common.h + build.ps1 + n3app 模板
  licenses/    natartos 的 AGPL 文本与 NOTICE
  docs/        VIDEO-OUT.md（上游对 videoout 这条链路的说明）
  LICENSE  NOTICE  THIRD-PARTY-NOTICES.md  README.md   上游原文
```

## 怎么重建这两个 .so

上游自带脚本，注意它们里面写死了作者自己的路径（`C:\N3 goggles\...`），要改成你的：

```powershell
# videoout（读已编码流 → 本地端口）
sdk\build.ps1 -Src ..\mods\h264\videoout.c -Out ..\mods\h264\n3videoout.so

# modloader
python modloader\build.py
```

需要 `zig`（脚本用 `ziglang cc -target aarch64-linux-gnu`）或等价的 aarch64 Linux 交叉工具链。

## 没有包含什么

- 其它 mod 的 `.so` 与示例图（`app/assets`、`docs/screenshots`，十几 MB，与本项目无关）
- 上游的 PC 端工具与网页 UI（本项目的 TUI 不依赖它们）

需要的话按 `NOTICE` 里的链接去上游取——AGPL 只要求**本仓库实际分发的二进制**有源码。

> 注：本目录里的 `README.md`、`docs/VIDEO-OUT.md` 等是上游原文，其中指向
> `docs/FIRMWARE.md`、`perma-root-exp/`、`app/` 之类**未收录文件**的链接在本仓库会失效。
