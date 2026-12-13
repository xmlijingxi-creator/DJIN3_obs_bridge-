# 许可文本

仓库整体许可见根 [`LICENSE`](../LICENSE)（AGPL-3.0）。本目录放**必须随二进制提供**的第三方许可：

| 文件 | 组件 |
|---|---|
| `libusb-win32-LGPL-3.0.txt` | `vendor/n3-b-mini/tools/libusb0.dll`（libusb-win32 1.2.6.0 x64） |

其余许可文本随组件放在原处：

| 组件 | 许可 | 位置 |
|---|---|---|
| n3-b-mini | MIT | `vendor/n3-b-mini/LICENSE` |
| OpenDJI | MIT | `vendor/n3-b-mini/tools/opendji_duml/LICENSE-OpenDJI.txt` |
| E420Z / natartos | AGPL-3.0 | `vendor/n3-b-mini/third_party/e420z/{LICENSE,src/licenses/}` |
| Khronos OMX 头 | Khronos | 各 `OMX_*.h` 文件头 |
| Python（仅打包产物） | PSF-2.0 | embeddable 包自带 |

## libusb-win32（LGPL-3.0）

未修改的官方 DLL（Copyright 2002-2009 S. Meyer; 2010 T. Robinson），以 `ctypes` **动态加载**：

1. **可替换** —— 换掉 `vendor/n3-b-mini/tools/libusb0.dll` 即生效（按文件名加载，不校验）；
2. **源码可得** —— <https://sourceforge.net/projects/libusb-win32/>，或开 issue 索取 1.2.6.0 源码归档。
