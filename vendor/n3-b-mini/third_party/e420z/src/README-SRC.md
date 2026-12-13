# 设备端 mod 源码

`payloads/n3mods.so` 与 `payloads/n3videoout.so` 的**对应源码**（AGPL 源码可得要求）。

| 二进制 | 源码 |
|---|---|
| `../payloads/n3mods.so` | `modloader/n3mods.c`（+ `build*.py`） |
| `../payloads/n3videoout.so` | `mods/h264/videoout.c` + `mods/h264/include/OMX_*.h` |

来源：**E420Z / N3 ROOT** — <https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP>
许可：AGPL-3.0（`LICENSE`；署名要求见仓库根 `NOTICE`）

```
modloader/  n3mods.c + 构建脚本
mods/h264/  videoout.c 等同目录 .c + OMX 头（不含 .so 产物）
sdk/        natartos_common.h + build.ps1 + n3app 模板
licenses/   natartos AGPL 文本与 NOTICE
```

重建（脚本里写死了上游作者的路径，要改）：

```powershell
sdk\build.ps1 -Src ..\mods\h264\videoout.c -Out ..\mods\h264\n3videoout.so
python modloader\build.py
```

需要 `zig`（`ziglang cc -target aarch64-linux-gnu`）或等价交叉工具链。

未收录：其它 mod 的 `.so`、`app/assets`、`docs/screenshots`（上游 README 里指向它们的链接会失效）。
AGPL 只要求**本仓库实际分发的二进制**有源码。
