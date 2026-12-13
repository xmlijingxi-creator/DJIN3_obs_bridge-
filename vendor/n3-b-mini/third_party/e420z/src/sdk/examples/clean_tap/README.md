# OSD-free clean tap — reference and limits

This example documents the **clean (pre-OSD) video points** on the N3 and why
there is no supported userspace capture API on firmware 0900. Constants are in
[`n3_clean_tap.h`](n3_clean_tap.h); the full investigation is in
[`docs/RAW-VIDEO-TAP.md`](../../../docs/RAW-VIDEO-TAP.md).

**There is no header-only capture path here.** The shipped SDK route is
[`../tunnel_stream/`](../tunnel_stream), which is the composited LCDC
writeback (OSD included).

## Where the clean video is

```
O4 / Sparrow2 (C5) --USB3 5 Gbps--> AP
    interface 3 "MA Channel", bulk IN 0x84, compressed H.265   <- clean
        -> OMX.dji.video_reader.wlvdec (H.265 -> YUV420SP)     <- clean
            -> OMX.dji.video_splitter.yuv
                -> extra_blending -> VOP plane 4 (1440x1080)   <- clean
                    -> gfx0/gfx1 blend                         <- OSD from here
                        -> VOP writeback plane 7 -> LCDC stream
                -> camera_2d.lazymode -> mdc_sender
                    -> zv900_liveview_pigeon_chn               <- legacy, unfed
```

| Point | Clean | Reachable |
|---|---|---|
| C5 interface 3 (H.265) | yes | only by the single usbfs/media claimer; no usbmon |
| `wlvdec` output | yes | inside the media-server graph; no second input |
| Video plane 4 | yes | `dumpframe` burst only (~6 fps for 8 MB frames), not a stream |
| Writeback plane 7 | no | `OMX.dji.video_reader.mdc` (shipped) |

## The pigeon channel is legacy

`zv900_liveview_pigeon_chn` is named after the **Pigeon RF modem in the older
goggles**, not the N3's Sparrow2. The N3 pipe config still wires a legacy
`mdc_sender` branch to it, but in a live O4 test (2026-12-04) a reader accepted
the URI and reported port 1920×1080 / stride 2048 / YUV420SP, then received
**0 frames in 3 s** while plane 4 kept running at ~59.94 fps. It is not a
usable camera channel on N3; the shipping app clears any stale override.

## The custom wlvdec pipeline is blocked

The only software route to clean 1080p with OSD intact was to take over the C5
reader (`OMX.dji.video_reader.wlvdec`). A bench probe showed why it cannot be
done safely: the component starts (`OMX_GetHandle`, URI and port definition
succeed), but the Idle transition crashes the UI process:

```
SIGSEGV in wl_prot_vdec_create / WlVdecSource::init
Abort: 'Can't get mb_channel, the rmlsync channel attr is not enabled'
```

It needs the media server's vendor `rmlsync`/`mb_channel` context. A normal
mod process does not have it, and a second reader is impossible. Do not attempt
it; the probe source is only evidence in `docs/research/wlvprobe.c`.

## Why usbfs does not help

The MA channel is a bulk endpoint: each transfer goes to one claimer.
`USBDEVFS_CLAIMINTERFACE` on interface 3 is an **active** claim — it competes
with the vendor media stack and stops the liveview. Passive observation needs
`usbmon`, which this kernel does not build or ship:

- no `/sys/kernel/debug/usb/usbmon`, no `/dev/usbmon*`
- no `usbmon` module in `/proc/modules`, `/sys/module` or `/vendor/lib/modules`
- no tracefs/kprobes (`kprobe_events`, `available_filter_functions` absent)

## Options

1. **Shipped tunnel** — LCDC writeback, 60 Mbps, OSD included, stable.
2. **Air-unit recording** — the clean-footage path; copy the file after flight.
3. `/proc/display/testcmd dumpframe` — tested on plane 5: `path` writes one
   frame, `dir` writes `num` files; ~6 fps for 1920×1080 ARGB (~50 MB/s), so a
   burst/still tool, not a live 60 fps stream. Plane 4 works when the O4 is
   live; format/path are undocumented.
4. **External USB 3 analyzer** inline on the C5 link — electrically passive and
   the only reliable clean capture found; invasive hardware, out of SDK scope.
5. **Custom `wlvdec` graph / second reader** — blocked: `WlVdecSource::init`
   crashes without the media server's `rmlsync`/`mb_channel` context.
6. usbfs claim, kernel `usbmon` injection, or boot/policy changes — active,
   forbidden, or both.

## If a future firmware exposes a tap

- Watch the C5 bus with usbmon, filter interface 3 endpoint 0x84.
- Capture first; validate framing/Annex-B offline with ffmpeg.
- Never claim the interface while the vendor liveview is running.
- Keep the writeback tunnel working as the fallback.

## Safety

- No device writes are required to use these constants.
- Do not write `/system`, the kernel, the boot image or the C5 firmware.
- Do not claim C5 interface 3 on a flying/active unit.
- No RF transmit or decryption. See [`docs/SAFETY.md`](../../../docs/SAFETY.md).
