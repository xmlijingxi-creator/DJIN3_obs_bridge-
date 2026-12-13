# 打包（免安装 Python）

```
release/
  build.py      构建：embeddable Python + payload + PyInstaller
  launcher.py   外壳：解包 payload → 用内置 python 跑 `-m n3tui`
  dist/         n3-suite-portable.zip / n3-suite-lite-portable.zip（不进 git）
  build/        cache（11 MB）+ 中间件（不进 git）
```

## 构建

```powershell
python release\build.py                        # 完整版
$env:N3_LITE="1"; python release\build.py      # 精简版
```

首次会下载 `python-3.12.10-embed-amd64.zip`（约 11 MB，缓存 + CRC 校验）。之后几十秒。

## 用

```powershell
Expand-Archive n3-suite-portable.zip -DestinationPath D:\tools
D:\tools\n3-suite\n3-suite.exe          # 或双击 启动.bat
```

首次运行解包到 exe 同目录 `data\<版本>\`（不可写时退 `%N3_SUITE_HOME%` → `%LOCALAPPDATA%` → `%TEMP%`）。
升级=换新 zip。两版互不覆盖。

| 产物 | 内容 |
|---|---|
| `n3-suite-portable.zip` | 全部功能 |
| `n3-suite-lite-portable.zip` | 只留看链路 + 出流；不含 `n3_start`/`gsh`/`run_rce`/`opendji_duml`；带 `LITE` 标记，菜单 8 项 |

## 单文件的坑

`onefile` 启动时先解包到 `%TEMP%`，这步在 Python 代码之前，失败只闪一下：

```
[PYI-xxxxx:ERROR] Could not create temporary directory!
```

| 触发条件 | 结果 |
|---|---|
| `%TEMP%` 不可写 / 被安全软件接管 | 启动即失败 |
| `%TEMP%` 含非 ASCII（中文用户名） | 同上，或 `failed to create runtime-tmpdir path C:\Users\???\...` |
| 杀软隔离解出的 `python.exe` | 闪退、无输出 |

`--runtime-tmpdir` 救不了第一种。**所以正式产物是 onedir（portable）**：无启动期解包，
中文路径/中文用户名/`%TEMP%` 坏掉都不影响。

## 包里有什么

| 有 | 没有（按需） |
|---|---|
| `n3tui/`、`vendor/`（含 `.so` **与对应源码** `e420z/src/`） | ffmpeg（TUI 里按 `F` 下，约 197 MB） |
| embeddable Python 3.12 x64 | libusb-win32 驱动（Zadig/inf-wizard 绑） |
| `LICENSE` / `NOTICE` / `licenses/`（zip 顶层可见） | `.state/` / `logs/`（首次运行自建） |
| `selftest.py` / `fetch_ffmpeg.py` / `bind_driver.py` | |

## 排障

| 现象 | 处理 |
|---|---|
| 双击闪一下 | 用 `启动.bat`（会 pause）或在 cmd 里跑 |
| `Could not create temporary directory!` | 用的是单文件版 → 换 portable zip |
| 解包失败（只读/被占用） | 换可写目录，或设 `N3_SUITE_HOME` |
| 找不到解释器 | `_internal` 丢了 → 整个 zip 重新解压 |

许可同源码版：整体 AGPL-3.0，`NOTICE` 里的 E420Z 署名须保留。
