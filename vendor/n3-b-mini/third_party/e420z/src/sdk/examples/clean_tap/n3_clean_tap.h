/*
 * n3_clean_tap.h - OSD-free video tap points on DJI Goggles N3.
 *
 * These constants document where the clean (pre-OSD) liveview exists and why
 * there is no supported userspace capture on firmware 0900. They are for
 * reference and for hardware-analyzer / future-firmware work, not a capture
 * API. See README.md in this directory and ../../../docs/RAW-VIDEO-TAP.md.
 *
 * Tested on DJI Goggles N3 firmware 0900 only.
 */
#ifndef N3_CLEAN_TAP_H
#define N3_CLEAN_TAP_H

/* ------------------------------------------------------------------ */
/* Internal C5 (DJI Sparrow2) USB - the compressed H.265 source.       */
/* ------------------------------------------------------------------ */
#define N3_CT_C5_VID              0x2ca3
#define N3_CT_C5_PID              0x1020
#define N3_CT_C5_PRODUCT          "C5"
#define N3_CT_C5_SPEED_MBPS       5000   /* USB 3 SuperSpeed Gen 1        */

/* The media ("MA") channel: compressed H.265, pre-decode, no OSD.    */
#define N3_CT_C5_IFACE_MA         3
#define N3_CT_C5_IFACE_NAME       "MA Channel"
#define N3_CT_C5_EP_IN            0x84   /* bulk IN  (video)              */
#define N3_CT_C5_EP_OUT           0x04   /* bulk OUT (control)            */
#define N3_CT_C5_EP_MAXPACKET     1024
#define N3_CT_C5_IFACE_CLASS      0xff
#define N3_CT_C5_IFACE_SUBCLASS   0x43
#define N3_CT_C5_IFACE_PROTOCOL   0x01

/* Other C5 interfaces are claimed through usbfs by vendor userspace.  */
#define N3_CT_C5_IFACE_USBFS_4    4
#define N3_CT_C5_IFACE_USBFS_7    7
#define N3_CT_C5_IFACE_USBFS_8    8
#define N3_CT_C5_IFACE_USBFS_9    9

/* usbfs node pattern is /dev/bus/usb/<bus>/<dev>; numbers are boot-dependent.
 * While idle, the node is held by dji_sdrs_agent and dji_sys. */

/* ------------------------------------------------------------------ */
/* Display composition (the OSD is baked into the writeback).          */
/* ------------------------------------------------------------------ */
#define N3_CT_VOP_PLANE_VIDEO     4      /* 1440x1080 NV12 camera plane   */
#define N3_CT_VOP_PLANE_GFX0      5      /* 1920x1080 ARGB dji_glasses    */
#define N3_CT_VOP_PLANE_GFX1      6      /* 1920x1080 ARGB compositor     */
#define N3_CT_VOP_PLANE_WRB       7      /* 1920x1080 rgb888-i32 writeback*/

#define N3_CT_MDC_LCDC_CHANNEL    "zv900_liveview_lcdc_chn"
#define N3_CT_MDC_PIGEON_CHANNEL  "zv900_liveview_pigeon_chn"  /* legacy Pigeon modem, unfed on N3 */
#define N3_CT_MDC_SECONDARY_CHANNEL "secondary_liveview_chn"   /* 640x360 USB iface 0, ep 0x81 */

/* The N3 liveview source is wlvdec, not a separate vc8000d decoder handle.
 * It requires the media server's rmlsync/mb_channel context: instantiating it
 * in a normal process crashes (SIGSEGV in WlVdecSource::init). Never use it as
 * an external capture source. */
#define N3_CT_WLVDEC_NEEDS_RMLSYNC 1
#define N3_CT_WLVDEC_COMP         "OMX.dji.video_reader.wlvdec"
#define N3_CT_SPLITTER_COMP       "OMX.dji.video_splitter.yuv"
#define N3_CT_DECODER_HEVC        "OMX.dji.video_decoder.hevc.vc8000d"
#define N3_CT_DECODER_AVC         "OMX.dji.video_decoder.avc.vc8000d"

/* ------------------------------------------------------------------ */
/* Mechanisms that would allow a passive tap - all absent on 0900.     */
/* ------------------------------------------------------------------ */
#define N3_CT_HAS_USBMON          0      /* no module, no debugfs node    */
#define N3_CT_HAS_KPROBES         0      /* no tracefs/kprobe_events      */
#define N3_CT_DEVMEM_WRITABLE     0      /* reads EPERM (devmem limit)    */
#define N3_CT_FMEM_WRITABLE       0      /* writes EINVAL (read-only)     */

/*
 * Recipe if a future firmware exposes a passive tap:
 *   1. Prefer usbmon on the C5 bus; filter the MA interface endpoint 0x84.
 *   2. Expect Annex-B H.265 with vendor framing; the AP decoder is the only
 *      reference parser, so capture first and validate offline with ffmpeg.
 *   3. Never claim interface 3 - that stops the vendor liveview.
 *
 * Until then: use the writeback tunnel (OSD included), or record on the air
 * unit. See sdk/examples/tunnel_stream/.
 */

#endif /* N3_CLEAN_TAP_H */
