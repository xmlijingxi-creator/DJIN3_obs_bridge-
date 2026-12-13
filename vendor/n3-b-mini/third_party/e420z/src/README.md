# N3 ROOT — DJI Goggles N3 control deck

<p align="center">
  <a href="docs/screenshot.png"><img src="docs/readme-hero.jpg" width="880" alt="N3 ROOT control deck — Connection page"></a>
</p>

<p align="center">
  <a href="https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP/releases/latest"><img src="https://img.shields.io/badge/release-v1.7.0-7c3aed" alt="Release v1.7.0"></a>
  <img src="https://img.shields.io/badge/firmware-0900-0ea5e9" alt="Firmware 0900">
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-1f2937" alt="Windows 10 / 11">
  <img src="https://img.shields.io/badge/license-AGPL--3.0-22c55e" alt="AGPL-3.0">
</p>

A Windows desktop app for **your own** DJI Goggles N3: a session-only root
shell, ADB, a modern control deck, theme and background patches, a native
in-goggles **E420Z** panel, **1080p60 goggles → PC video out**, a live USB
debug preview, and an in-goggles app SDK.

**License:** GNU **AGPL-3.0**. It is free to use; if you share, publish or run a
modified version as a service, **you must credit E420Z / N3 ROOT and keep it
free/open under the AGPL** — see [`NOTICE`](NOTICE) and [`LICENSE`](LICENSE).

Built and tested against firmware **0900**. Firmware **1300** is
**experimental** (one reported success after Administrator + closing DJI
Assistant 2); other builds are untested. The root payload, menu/vtable
addresses, USB composition, `dji_glasses` internals and vendor OMX components
are build-specific. See [`docs/FIRMWARE.md`](docs/FIRMWARE.md).

> [!WARNING]
> **Never write to `/system`.** The goggles run dm-verity mode 2
> (`restart_on_corruption`). A `/system` write without a full hash-tree
> recalculation bricks the device on the next reboot, and there is **no known
> unbrick path**. This project writes only `/vendor` and `/data/local/tmp`.
> Read [`docs/SAFETY.md`](docs/SAFETY.md) first.

> [!IMPORTANT]
> **Experimental software.** The E420Z menu row/panel, PC → Goggles, Goggles
> Stream and all display/input hooks are experimental and can leave the UI in a
> bad state. **Connection → Recover stock UI** (or a power cycle) always restores
> stock, because nothing is installed in the boot chain.

> [!NOTE]
> **Session-only.** The root shell is the stock `dji_blackbox` RCE and is removed
> by **Stop root** or a reboot. `/vendor` is remounted read-write only for a
> push, then set back to read-only.

---

## Support the project

N3 ROOT is open source. Donations go straight back into hardware, testing and
late-night debugging.

| | Address |
|---|---|
| **Bitcoin (BTC)** | `bc1qrs9rdj9rklllyp624hlkd6n0v347nsvaae4sa0` |
| **Ethereum (ETH)** | `0x49d006ff56d4848d2D21F161abDE80BD09210e74` |

Always double-check the address before sending — crypto transfers are
irreversible.

---

## What it does

| Page | What it does |
|---|---|
| **Connection** | Live USB / root shell / ADB state, **Find N3** (USB VID/PID → RNDIS adapter → port 4444), first-run environment check (firmware, Administrator, DJI Assistant 2), ADB enable, UI restart and stock-UI recovery. |
| **E420Z** | Goggles-side live preview (160×90 … 1920×1080), full-resolution screenshots, GIF recording and quick theme/menu actions. |
| **PC → Goggles** | Sends this desktop **into** the goggles through the **`vc8000d` hardware decoder tunnel** into `extra_blending`, at 1080p60 H.264/H.265. No JPEG frame-injection path. |
| **Goggles Stream** | The opposite direction: the goggles' LCDC writeback re-encoded by a **second vc8000e** at a 60 Mbps target and normalized to 60 fps on the PC. The goggles' **internal recorder/background encoder must be off** for 60 Mbps; otherwise Start fails safely with a clear message. Telemetry rail and fullscreen. |
| **Sparrow2** | Read-only radio research: firmware inventory, shipped console/test tools, and the documented limits. No transmit, no IQ. |
| **Root Shell** | Embedded uid 0 console in `dji_services`, with `/system` writes blocked. |
| **Mods & UI** | Install/remove `/vendor` mods, themes, custom background, menu apps, and full revert. |
| **Logs** | Tail NATARTOS / N3MODS / UI / CAPTURE / WEB logs. |
| **Settings** | Preferences, accent, motion, density, theme picker, safety key and app version. |

**Highlights**

- **Goggles → PC:** 1920×1080 H.264 from a **second vc8000e** fed by the LCDC
  writeback. A 60 Mbps target replaces the vendor pipe's **10 Mbps** cap;
  measured **57.9 Mbps** with a DJI O4 live feed. The PC normalizes to CFR 60 fps
  (NVENC, copy fallback). The goggles' **internal recorder/background encoder**
  owns the vc8000e, so Goggles Stream preflights it and refuses 60 Mbps until
  recording/instant replay is off. The writeback is composited, so the OSD is
  included; clean H.265 exists only on the internal C5 USB link, which has no
  passive userspace tap on this firmware — see
  [`docs/RAW-VIDEO-TAP.md`](docs/RAW-VIDEO-TAP.md).
- **SELinux stays enforcing:** no reachable runtime domain (`dji_services`,
  `su`, non-root `shell`) can `setenforce`; kernel-memory writes are blocked. See
  [`docs/SELINUX-TOGGLE.md`](docs/SELINUX-TOGGLE.md).
- **PC → goggles:** 1080p60 H.264/H.265 through the **hardware `vc8000d`
  decoder tunnel** into `extra_blending`; see
  [`docs/PC-TO-GOGGLES.md`](docs/PC-TO-GOGGLES.md).
- **Find N3:** matches the goggles by `USB\VID_2CA3` and reads the IP/neighbours
  of **its** RNDIS adapter. It never falls back to Wi-Fi or a home LAN, and it
  says whether the failure is “no USB”, “no RNDIS” or “RNDIS up, no shell”.
- **First-run safety check:** firmware support (`dji.prop.external_version`),
  Windows elevation and DJI Assistant 2 detection, with **Relaunch as
  administrator** and **Close DJI Assistant 2**; see
  [`docs/FIRMWARE.md`](docs/FIRMWARE.md).
- **In-goggles SDK:** build freestanding `.so` apps with the natartos-style
  loader contract ([`sdk/`](sdk)).

## Permanent root / ADB (experimental)

The static design for a **boot-persistent root ADB** shell is in
[`perma-root-exp/`](perma-root-exp). It uses the stock `sys_perf_monitor`
root service to run `/data/dji/boot-adb.sh` within ~60 s of boot, switches the
USB composition to adb, and starts `adbd` with `--root_seclabel=u:r:su:s0`
(uid 0 in `u:r:su:s0`).

It writes only `/data` plus four tiny hook filenames under
`/blackbox/system/sys_perf`; **no `/system` or `/vendor`**. It is **not armed**
by default: the plan requires the benign hook first, has a kill switch, and
documents removal/recovery. See
[`perma-root-exp/README.md`](perma-root-exp/README.md).

Device-wide root covers non-verity paths; `/system` stays read-only. See
[`perma-root-exp/DEVICE-WIDE-ROOT.md`](perma-root-exp/DEVICE-WIDE-ROOT.md).

---

## Screenshots

### Control deck

<table>
<tr>
<td align="center" width="33%"><a href="docs/screenshots/web_connection.png"><img src="docs/screenshots/thumbs/web_connection.jpg" width="360" alt="Connection page"></a><br><sub><b>Connection</b> — USB, root shell, ADB, recovery</sub></td>
<td align="center" width="33%"><a href="docs/screenshots/web_e420z.png"><img src="docs/screenshots/thumbs/web_e420z.jpg" width="360" alt="E420Z page"></a><br><sub><b>E420Z</b> — live preview, scales, screenshots</sub></td>
</tr>
<tr>
<td align="center" width="33%"><a href="docs/screenshots/web_gstream.png"><img src="docs/screenshots/thumbs/web_gstream.jpg" width="360" alt="Goggles Stream page"></a><br><sub><b>Goggles Stream</b> — 1080p60 → PC</sub></td>
<td align="center" width="33%"><a href="docs/screenshots/web_sparrow2.png"><img src="docs/screenshots/thumbs/web_sparrow2.jpg" width="360" alt="Sparrow2 page"></a><br><sub><b>Sparrow2</b> — read-only radio research</sub></td>
<td align="center" width="33%"><a href="docs/screenshots/web_root_shell.png"><img src="docs/screenshots/thumbs/web_root_shell.jpg" width="360" alt="Root Shell page"></a><br><sub><b>Root Shell</b> — uid 0 console</sub></td>
</tr>
<tr>
<td align="center" width="33%"><a href="docs/screenshots/web_mods.png"><img src="docs/screenshots/thumbs/web_mods.jpg" width="360" alt="Mods and UI page"></a><br><sub><b>Mods &amp; UI</b> — install, themes, revert</sub></td>
<td align="center" width="33%"><a href="docs/screenshots/web_logs.png"><img src="docs/screenshots/thumbs/web_logs.jpg" width="360" alt="Logs page"></a><br><sub><b>Logs</b> — five live tabs</sub></td>
<td align="center" width="33%"><a href="docs/screenshots/web_settings.png"><img src="docs/screenshots/thumbs/web_settings.jpg" width="360" alt="Settings page"></a><br><sub><b>Settings</b> — prefs, theme, safety key</sub></td>
</tr>
</table>

---

## Requirements

### Hardware

- **DJI Goggles N3**, firmware **0900** (supported/tested). Firmware **1300** is
  experimental; other builds are untested — see
  [`docs/FIRMWARE.md`](docs/FIRMWARE.md).
- A USB-C **data** cable — charge-only cables will not enumerate.
- Optional: O4 air unit / aircraft for a live camera link. The UI, root shell,
  PC → Goggles and Goggles Stream work without one; Goggles Stream's **60 Mbps**
  mode also needs the goggles' internal recorder/instant replay to be off.

> **Before Start root:** close **DJI Assistant 2** completely (window, tray and
> background service — it can hold USB interface 4) and run N3 ROOT **as
> Administrator** (the static `192.168.60.x` fallback needs elevation).
> **Firmware 0900 is the only tested build; 1300 is experimental.** The app
> shows a first-run environment check; see [`docs/FIRMWARE.md`](docs/FIRMWARE.md).

### PC

- **Windows 10/11 x64.**
- **Python 3.12.**
- Python packages: `py -3.12 -m pip install -r requirements.txt`
  (`pywebview`, `Pillow`, and `customtkinter` for the Tk fallback).
- **Microsoft Edge WebView2 runtime** — preinstalled on Windows 11 and most
  Windows 10 installs; install the Evergreen runtime if the window is blank.
- **libusb0 driver** bound to the goggles' blackbox interface (Zadig →
  WinUSB/libusb0). This is the root-shell transport.
- **Android platform-tools** (`adb.exe`) in `PATH` or `C:\platform-tools` for
  ADB, live preview, screenshots, file pulls and PC → Goggles.
- **ffmpeg** in `PATH`, `tools\ffmpeg.exe`, or via `FFMPEG=...` for the
  **Goggles Stream** page.

### Per feature

| Feature | Also needs |
|---|---|
| Control deck UI | WebView2 runtime (falls back to the Tk app) |
| Root shell | libusb0 driver on the goggles |
| ADB / files / logs | `adb.exe` from platform-tools |
| E420Z live preview + screenshots | ADB, plus the `n3live` mod from Mods & UI |
| PC → Goggles (desktop → goggles) | ADB **and** the root shell, plus the **hardware decoder-tunnel** mod (`n3h264live`) |
| Goggles Stream (goggles → PC) | the root shell, the **60 Mbps stream** mod, **ffmpeg** on the PC, and the goggles' internal recorder/instant replay **off** for 60 Mbps |
| Themes / custom background | a local copy of the stock `libew_gls_stock.so` (DJI binary, not in this repo) |
| E420Z stock row / panel | install the menu mods from Mods & UI |

The Linux/macOS app can use an already-enabled ADB connection; the
`dji_blackbox` root-shell step is Windows-only in this release. A small
ADB-based backup/recovery CLI is in [`linux/`](linux).

---

## Install and run

```powershell
git clone https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP.git N3-ROOT
cd N3-ROOT
py -3.12 -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File run.ps1
```

Or double-click **`Start N3 ROOT.cmd`**. It launches the pywebview UI and falls
back to Tk automatically if pywebview or the web files are missing:

```powershell
py -3.12 app\webapp.py    # control deck (default)
py -3.12 app\main.py      # classic Tk app (fallback)
```

### First run

1. Connect the goggles by USB and power them on.
2. **Connection → Environment check** then **Start root** — close **DJI
   Assistant 2** completely and run N3 ROOT **as Administrator**; the app shows
   firmware, elevation and any Assistant 2 process. The RNDIS address is
   discovered automatically; `N3_HOST` overrides the scan if needed.
3. **Enable ADB** for live preview, screenshots, PC → Goggles and file pulls.
4. **E420Z → Start live** for the UI preview.
5. **Goggles Stream → Start stream** to view the goggles' encoder on the PC.
   For 60 Mbps, turn off the goggles' internal recording/instant replay first;
   otherwise the app refuses safely with a clear message.
6. **Mods & UI** for themes, background and the native menu row.

### Recover from a black screen

Open the app and use **Connection → Recover stock UI**, or from a terminal:

```powershell
py -3.12 -c "import sys; sys.path.insert(0,'app'); import n3ctl; n3ctl.start_stock_ui()"
```

A power cycle also restores stock, because nothing is in the boot chain.

---

## How the root shell works

The goggles ship a `dji_blackbox` USB log-export path. Its protocol can be
driven from the PC to spawn a shell in the `dji_services` SELinux domain
(uid 0). The app uses it for `/vendor` pushes and UI restarts, and closes it on
**Stop root**.

The helper now identifies the goggles' **Remote NDIS** adapter by USB PnP ID,
renews DHCP if it only has an APIPA address, and can temporarily add
`192.168.60.1/24` / `192.168.42.1/24` / `192.168.137.1/24` to that adapter to
find a shell on an unusual lease. Only the DJI adapter is touched; the address
is removed on Stop root or app exit.

Run N3 ROOT **as Administrator** and close **DJI Assistant 2** completely
(window, tray and background service). The app's **Environment check** covers
both, and the first-run check explains the fix before the payload is sent.

Detailed write-ups and evidence:

- [`docs/ROOT-EXPLOIT.md`](docs/ROOT-EXPLOIT.md)
- [`docs/REPRODUCE.md`](docs/REPRODUCE.md)
- [`docs/ADB-ROOT.md`](docs/ADB-ROOT.md)
- [`docs/SELINUX.md`](docs/SELINUX.md)

No firmware is decrypted, no keys/OTP are touched, and no boot persistence is
installed.

---

## Mods and the in-goggles SDK

| Mod | Purpose |
|---|---|
| `mods/capture` | Safe thread-only dmabuf screenshots; no display detour. |
| `mods/h264` | `encstream` (goggles → PC 60 Mbps tunnel), `h264live` (PC → goggles hardware tunnel), `enctunnel`/`enctranscode` (research), `videc`. |
| `mods/n3live` | Live preview source (dmabuf downscale + FIFO). |
| `mods/n3menu` | Custom in-goggles menu — **experimental/beta**. |
| `mods/paint` | Minimal overlay proof. |
| `sdk/` | `n3app.h` / `n3app.c`, template, `build.ps1`, and the mod contract. |

SDK documentation: [`sdk/README.md`](sdk/README.md),
[`docs/OVERLAY-SDK.md`](docs/OVERLAY-SDK.md).

### Stability

| Area | Status |
|---|---|
| Control deck, live preview, screenshots, root/ADB | **Stable** |
| Themes / background | **Low risk**, reversible |
| E420Z menu row / panel | **Experimental** (legacy; removal planned) |
| PC → Goggles (hardware tunnel) | **Experimental** — 1080p60 |
| Goggles Stream | **Experimental** — 60 Mbps requires the internal recorder off; safe preflight |
| H.264/H.265 PC → goggles | **Working** (1080p60, both tested) |
| Firmware 1300 root shell | **Experimental** — one reported success; `body=d6` unresolved |
| Legacy G3 menu/popen/template mods | **Removed** (unsafe on N3) |

Full table: [`docs/EXPERIMENTAL.md`](docs/EXPERIMENTAL.md).

---

## Repository layout

```
app/            pywebview control deck, n3ctl, gstream, h264send
app/web/        HTML/CSS/JS UI and API.md
app/plugins/    mods discovered by the app
app/tools/      root-shell, USB, capture and debug tools
exploit/        root-shell / blackbox transport references
sdk/            in-goggles app SDK (header, framework, template, build)
mods/           capture, stream, h264, n3live, n3menu, paint
docs/           safety, exploit, video, UI, SDK and architecture notes
linux/          ADB-based backup/recovery CLI
tests/          host tests and probes
```

Local-only (not committed, see `.gitignore`):
`app/assets/libew_gls_stock.so`, `app/assets/dji_glasses_vendor`,
`app/state/`, recordings. Put your own stock lib and vendor loader there to
build themes; they come from your device/firmware and are not redistributed.

---

## Version and firmware

- **Latest release:** [v1.7.0](https://github.com/E420Z/DJI-GOGGLE-N3-ADB-ROOT-SHELL-APP/releases/tag/v1.7.0)
  — first-run firmware/Administrator/DJI Assistant 2 checks, robust root start,
  and the Goggles Stream stale-lock + recorder preflight.
- **Release notes:** [`docs/RELEASE-v1.7.0.md`](docs/RELEASE-v1.7.0.md)
- **Changelog:** [`docs/CHANGELOG.md`](docs/CHANGELOG.md)
- **Tested firmware:** **0900 supported**; **1300 experimental** (one reported
  success after Administrator + closing DJI Assistant 2; `body=d6` unresolved);
  other builds untested. Check `dji.prop.external_version` and
  [`docs/FIRMWARE.md`](docs/FIRMWARE.md) before writing `/vendor`.

Goggles Stream's 60 Mbps mode uses a second vc8000e and requires the goggles'
internal recorder/background encoder to be off; otherwise Start fails safely
with a clear message. The direct-VENC whole-screen path is planned for a later
release.

---

## Safety

This project is for **your own goggles**, on your bench.

- **No `/system` writes**, no dm-verity or partition changes.
- No OTP, RPMB, fuse, bootloader, SPI or NVRAM writes.
- The root shell is the stock `dji_blackbox` RCE; **session-only**, removed by
  Stop root or a reboot.
- `/vendor` is remounted read-write only while pushing mods, then read-only.
- **Recover stock UI** always restarts `dji_glasses`, even if a mod breaks the
  screen.
- The live preview and debug hooks are **read-only**; they never suppress real
  display frames.
- No RF transmit, jamming, spoofing or interception. Receive-only research
  only. Follow local law.

Read [`docs/SAFETY.md`](docs/SAFETY.md) and
[`docs/EXPERIMENTAL.md`](docs/EXPERIMENTAL.md) before using anything that writes
to `/vendor`.

---

## Credits and licensing

- **License:** the project is **GNU AGPL-3.0** — see [`LICENSE`](LICENSE) and
  [`NOTICE`](NOTICE). It is free to use. If you share, publish, fork or run a
  modified version as a service, **keep the NOTICE and credit E420Z / N3 ROOT**
  with a link to this repository. Derivatives and network services must remain
  AGPL-3.0 and open.
- The in-goggles mod framework is derived from **natartos** (AGPL-3.0). The
  natartos-derived header and mods keep that license; see
  [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md) and [`licenses/`](licenses).
- Thanks to the DJI FPV/open-source community (natartos, toolya, fpv-wtf,
  dji-firmware-tools) for public research and tooling.
- Thanks to **@savas8008** for the detailed firmware-1300 report, diagnostics
  and reproduction notes.
- DJI, Goggles and O4 are trademarks of DJI. This is an independent project,
  not affiliated with or endorsed by DJI.
- DJI binaries are **not** included.
- Built with **Claude Code** and **DeepSeek V4.1 Flash**.

**Use only on hardware you own. No warranty.**
