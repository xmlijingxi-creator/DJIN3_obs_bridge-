/*
 * n3_tunnel_stream.h - constants for the goggles -> PC 60 Mbps tunnel.
 *
 * The LCDC writeback reader is tunnelled into a second vc8000e; the encoded
 * Annex-B is served on TCP 5573. See README.md in this directory.
 *
 * Tested on DJI Goggles N3 firmware 0900 only.
 */
#ifndef N3_TUNNEL_STREAM_H
#define N3_TUNNEL_STREAM_H

#include <OMX_Types.h>
#include <OMX_Index.h>

#define N3_TS_READER_COMP   "OMX.dji.video_reader.mdc"
#define N3_TS_ENCODER_COMP  "OMX.dji.video_encoder.avc.vc8000e"
#define N3_TS_CHANNEL_JSON  "{\"channel_id\":1,\"device\":\"local_mdc\"," \
                            "\"name\":\"zv900_liveview_lcdc_chn\",\"type\":0}"
#define N3_TS_PORT          5573
#define N3_TS_ARM_PATH      "/data/local/tmp/encstream_on"
#define N3_TS_STAT_PATH     "/data/local/tmp/encstream.stat"

#define N3_TS_WIDTH         1920
#define N3_TS_HEIGHT        1080
#define N3_TS_STRIDE        2048
#define N3_TS_BITRATE       60000000
#define N3_TS_RING_BYTES    (8 * 1024 * 1024)

/* Vendor vencMode parameter (OMX_PARAM_U32TYPE, nPortIndex = 1). */
#define N3_TS_INDEX_VENC_MODE ((OMX_INDEXTYPE)0x7f000026)
#define N3_TS_MODE_STORAGE    0
#define N3_TS_MODE_LIVEVIEW   1

/* Real vc8000e sequence header (High, level 5.2), 40 bytes. The encoder does
 * not emit SPS/PPS in-band; send this before every IDR. */
static const unsigned char N3_TS_SPS_PPS[40] = {
    0x00, 0x00, 0x00, 0x01, 0x67, 0x64, 0x00, 0x34, 0xac, 0x4d, 0x00, 0xf0,
    0x04, 0x4f, 0xcb, 0x35, 0x01, 0x01, 0x01, 0x40, 0x00, 0x00, 0x03, 0x00,
    0x40, 0x00, 0x00, 0x1e, 0x03, 0xc7, 0x0c, 0xa8,
    0x00, 0x00, 0x00, 0x01, 0x68, 0xee, 0x3c, 0xb0,
};

/*
 * Recipe:
 *   1. encoder: port 0 in 1920x1080 YUV420SP stride 2048; port 1 out AVC
 *      nBitrate = 60M, 4 buffers; vencMode storage via SetParameter.
 *   2. reader: URI above; output port stride 2048, 4 buffers.
 *   3. OMX_SetupTunnel(reader, out, encoder, 0).
 *   4. allocate encoder port-1 buffers BEFORE Idle.
 *   5. Idle both, Executing both, OMX_FillThisBuffer on the output buffers.
 *   6. prepend N3_TS_SPS_PPS before every IDR; start clients on an IDR.
 */

#endif /* N3_TUNNEL_STREAM_H */
