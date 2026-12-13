# 打包（免安装 Python）

```
release/
  build.py       构建脚本（下载 embeddable Python → 组 payload → PyInstaller）
  launcher.py    外壳程序（解包 payload + 转调 `-m n3tui`）
  dist/
    n3-suite-portable.zip      ← 正式产物：解压即用
    portable/n3-suite/          解压后的目录（n3-suite.exe + _internal + 启动.bat）
    n3-suite.exe               ← 可选：单文件（见下"单文件的坑"）
  build/         中间产物（不进 git）
```

## 构建

```powershell
cd n3-suite
python release\build.py            # 产出 portable 目录 + zip
$env:N3_ONEFILE="1"; python release\build.py   # 额外产出单文件 exe
```

首次构建会下载 `python-3.12.10-embed-amd64.zip`（约 11 MB，缓存在 `release/build/cache/`，
带 CRC 校验；不完整会自动重下）。之后重建只需几十秒。

## 两种产物

| 产物 | 内容 |
|---|---|
| `dist/n3-suite-portable.zip` | 完整版：含部署布防、root 命令台、急救 |
| `dist/n3-suite-lite-portable.zip` | 精简版：只留看链路 + 出流（不含 `n3_start` / `gsh` / `run_rce` / `opendji_duml`） |

```powershell
python release\build.py                        # 完整版
$env:N3_LITE="1"; python release\build.py      # 精简版（另存为 *-lite-portable.zip）
```

精简版包根带 `LITE` 标记，TUI 启动即进精简模式；菜单 8 项，且**不能布防**
（5571 需先用完整版布防一次）。

## 正式用法：解压 zip 就跑

```powershell
Expand-Archive n3-suite-portable.zip -DestinationPath D:\tools
D:\tools\n3-suite\n3-suite.exe          # 或双击 启动.bat
D:\tools\n3-suite\n3-suite.exe --probe  # 参数原样透传
```

首次运行把内置负载解包到 **exe 同目录的 `data\<版本>\`**（不可写时退到
`%N3_SUITE_HOME%` → `%LOCALAPPDATA%` → `%TEMP%`）。目录里就是完整的
`n3tui + vendor/n3-b-mini + python`，`.state/` 与 `logs/` 也在那儿。

**升级**：换新的 zip，解到新目录即可；版本号变了会解到新 `data\`，旧目录可删。

## 单文件的坑（为什么"打包后无法运行"）

单文件 exe 是 PyInstaller 的 `onefile` 模式：**启动时先把自己解包到临时目录**，
这段逻辑在 Python 代码之前执行，出问题时我们看到的就是一闪而过、或者：

```
[PYI-xxxxx:ERROR] Could not create temporary directory!
```

实测在下面这些情况会挂（都发生在我们的代码跑起来之前，程序无法兜住）：

| 情况 | 现象 |
|---|---|
| `%TEMP%` 不可写 / 被安全软件接管 / 被清理 | `Could not create temporary directory!` |
| `%TEMP%` 里含非 ASCII（用户名是中文时 `${USERPROFILE}\AppData\Local\Temp` 就是） | 同上，或 `failed to create runtime-tmpdir path C:\Users\???\...` |
| 杀软把解出来的 `python.exe` 隔离 | 启动后立刻退出，无输出 |
| 解包目录残留旧版本 | 跑的还是上一版代码（已修：按 payload 指纹校验并自动重解） |

`--runtime-tmpdir` 也救不了第一种情况（它自己也要先创建目录）。

**所以正式产物是 portable（onedir）**：没有启动期解包，`_internal` 就在旁边，
中文路径、中文用户名、`%TEMP%` 坏掉都不影响。单文件只在"路径和目标机器都干净"时可用。

## 包里有什么 / 没有

| 有 | 没有（按需） |
|---|---|
| `n3tui/`、`vendor/n3-b-mini/`（含两个 `.so` 与 AGPL 许可证） | **ffmpeg**（TUI 里按 `F` 下载便携版，约 197 MB） |
| embeddable Python 3.12（64 位） | 眼镜驱动（libusb-win32 需在设备管理器/Zadig 里绑） |
| `selftest.py`、`fetch_ffmpeg.py`、`docs/` | `.state/`、`logs/`（首次运行自建） |

## 排障

| 现象 | 处理 |
|---|---|
| 双击闪一下就没 | 用 `启动.bat`（会 `pause` 停在报错上），或在 cmd 里跑 exe 看输出 |
| `Could not create temporary directory!` | 用的是单文件版 → 换 `n3-suite-portable.zip` |
| 解包失败：目标目录只读/被占用 | 放到可写目录；或设 `N3_SUITE_HOME` 指到可写路径 |
| 提示找不到解释器 | `_internal` 目录丢了：重新解压整个 zip，别只拷 exe |

## 许可

与源码版一致：**仓库整体 AGPL-3.0**（见根 `LICENSE` / `NOTICE`）。包里已经带了设备端
mod 的对应源码（`vendor/n3-b-mini/third_party/e420z/src/`），所以分发这个 zip 时源码是
齐全的——但仍需保留 `NOTICE` 里的 E420Z / N3 ROOT 署名与链接。
