# Goggles → PC 60 Mbps tunnel — SDK reference

The shipped Goggles Stream route: the goggles' **LCDC writeback** is re-encoded
by a **second vc8000e** and sent to the PC with no PC transcode.

```
LCDC writeback (zv900_liveview_lcdc_chn)
  -> OMX.dji.video_reader.mdc                 (stride 2048, slice 1080)
  -> OMX_SetupTunnel(reader, out, encoder, 0)
  -> OMX.dji.video_encoder.avc.vc8000e        (second instance)
       port 1 nBitrate = 60000000, vencMode 0 (storage)
  -> Annex-B H.264, SPS/PPS before every IDR
  -> USB TCP 5573
  -> PC: ffmpeg -c copy, wallclock timestamps -> fMP4 -> MSE
```

Measured with a DJI O4 live feed (firmware 0900, 2026-12-04):

| | |
|---|---|
| Resolution | 1920×1080 |
| Bitrate | **57.9 Mbps** (3 s pull), **58.4 Mbps** sustained in the app |
| Frame buffers | ~120/s for 60 Hz content (duplicates) |
| Drops | 0 |
| Static UI | 7–13 Mbps at the same target |

## Why a second encoder

`/system/etc/app_liveview_pipe.json` (read-only, dm-verity) sets
`"bitRate":10000000` on the vendor encoder. This project never writes
`/system`, so raising the vendor pipe is not an option. The LCDC channel is
readable in parallel, and a second encoder instance is available, so the new
route tunnels the reader into it.

**Tunnelling is required.** Filling encoder input buffers with copied YUV
crashes `VC8000EVideoEnc::processBuffer+2844`; the tunnel supplies the vendor's
own buffers and metadata.

## Components and ports

| Role | Component | Port | Direction | Notes |
|---|---|---|---|---|
| Reader | `OMX.dji.video_reader.mdc` | out | out | URI JSON below |
| Encoder | `OMX.dji.video_encoder.avc.vc8000e` | 0 | in | tunnelled |
| Encoder | same | 1 | out | YUV420SP in / AVC out, 60M |

Reader URL:

```json
{"channel_id":1,"device":"local_mdc","name":"zv900_liveview_lcdc_chn","type":0}
```

Set the reader output and encoder input to `1920x1080`, `nStride=2048`,
`nSliceHeight=1080`, `YUV420SP`, 4 buffers. The hardware output is linear NV12
with stride **2048** (the port may report 1920; use 2048).

## Parameters

- **Bitrate:** set `format.video.nBitrate = 60000000` on encoder port 1 while
  Loaded. It survives Idle (read back 60000000). This is what the vendor
  `PipeBuilder` does with `OMX_SetParameter(OMX_IndexParamPortDefinition)`
  (`0x02000001`).
- **Runtime bitrate:** `OMX_IndexParamVideoBitrate` (`0x06000004`) is handled by
  `OMX_SetConfig` in this component (not SetParameter). It requires
  `nPortIndex != 1` and `eControlRate = 2` (CBR), then calls
  `duss_hal_venc_set_ratectrl`, which returns `0x80001001` for every value.
  Do not rely on it.
- **Mode:** vendor index `0x7f000026`, `OMX_PARAM_U32TYPE` (16 bytes,
  `nPortIndex=1`). The pipe-builder map is **storage=0**, liveview=1,
  vision_storage=1. Storage matches the vendor pipe.
- **Frame rate:** `OMX_IndexConfigVideoFramerate` (`0x06000012`) and the AVC
  intra period (`0x06000019`) return `0x80001006`; the encoder does not drop.
  The graph emits ~120 buffers/s for 60 Hz content, so the PC timestamps with
  `-use_wallclock_as_timestamps 1` instead of a fixed `-framerate`.
- **SPS/PPS:** the encoder emits none in-band. Prepend the real 40-byte vc8000e
  header (`n3_tunnel_stream.h`) before every IDR and start each client on an
  IDR.

## Stream protocol

- TCP **5573**, one client at a time.
- Annex-B H.264. On connect: wait for the next IDR, send SPS/PPS + IDR.
- On every later IDR: SPS/PPS + IDR (safe reconnects and late joins).
- 8 MB ring; stale frames are dropped rather than blocking the encoder.
- Stats: `/data/local/tmp/encstream.stat`
  (`client frames bytes dropped sent`).
- Armed by `/data/local/tmp/encstream_on`; stops when that file is removed.

## Build

```powershell
powershell -ExecutionPolicy Bypass -File sdk\build.ps1 `
  -Src ..\mods\h264\encstream.c -Out ..\mods\h264\n3encstream.so
```

The source is `mods/h264/encstream.c`; the app deploys it to
`/vendor/n3encstream.so` and restarts the UI with `hook_overlay.so` +
`n3encstream.so`.

## Safety

- Read-only consumer of the LCDC channel; the media pipeline is not started,
  stopped or reconfigured.
- `/vendor` is remounted read-write only for the push, then read-only.
- Writes are limited to `/vendor/n3encstream.so` and `/data/local/tmp`.
- No `/system`, verity, partition, OTP, fuse or RF changes.
- The app-liveview properties make the goggles show the (empty) app-liveview
  feed while streaming; with no camera source that is a black screen. Stop or
  **Recover stock UI** restores the UI.
