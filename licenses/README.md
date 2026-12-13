# 许可文本汇总

仓库整体的许可见根目录 [`LICENSE`](../LICENSE)（AGPL-3.0）。这里放的是**需要随二进制一起
提供的第三方许可文本**，以及对它们在本仓库中位置的说明。

| 文件 | 对应组件 | 许可 | 组件在本仓库的位置 |
|---|---|---|---|
| `libusb-win32-LGPL-3.0.txt` | libusb-win32 1.2.6.0（x64 DLL） | LGPL-3.0 | `vendor/n3-b-mini/tools/libusb0.dll` |

其余组件的许可文本已随组件本身放在原处：

| 组件 | 许可 | 文本位置 |
|---|---|---|
| n3-b-mini（vendored） | MIT | `vendor/n3-b-mini/LICENSE`（+ 它自己的 `NOTICE`） |
| OpenDJI / opendji_duml | MIT | `vendor/n3-b-mini/tools/opendji_duml/LICENSE-OpenDJI.txt` |
| E420Z / N3 ROOT（设备端 mod 与其源码） | AGPL-3.0 | `vendor/n3-b-mini/third_party/e420z/LICENSE` 与 `.../e420z/src/LICENSE` |
| natartos（mod 加载器框架） | AGPL-3.0 | `.../e420z/src/licenses/NATARTOS-AGPL-3.0.txt` |
| Khronos OpenMAX IL 头文件 | Khronos 许可（MIT 式） | 声明保留在 `.../e420z/src/mods/h264/include/OMX_*.h` 文件头 |
| Python（embeddable，仅打包产物） | PSF-2.0 | `release/build/payload/python/LICENSE.txt`（不进 git） |

## libusb-win32 的 LGPL 义务

`libusb0.dll` 是**未修改的**官方二进制（libusb-win32 1.2.6.0，x64，
Copyright 2002-2009 S. Meyer; 2010 T. Robinson），以**动态链接**方式通过 `ctypes` 加载，
不是静态链接进我们的程序。因此：

1. **可替换**：把 `vendor/n3-b-mini/tools/libusb0.dll` 换成你自己的构建即可生效
   （`vendor/n3-b-mini/tools/dji_usb.py` 按文件名加载，不做校验），满足 LGPL 的
   "允许用户替换库"要求。
2. **源码可得**：上游源码在 <https://sourceforge.net/projects/libusb-win32/>
   （LGPL-3.0）。本仓库只分发未修改的二进制；如需对应源码，用上面的上游地址，
   或开 issue 索取（我们会提供同一版本 1.2.6.0 的源码归档）。
3. **许可文本**：见本目录 `libusb-win32-LGPL-3.0.txt`。
