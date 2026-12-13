/*
 * n3encstream - 60 Mbps goggles -> PC H.264 stream from the LCDC writeback.
 *
 * Reader (OMX.dji.video_reader.mdc on zv900_liveview_lcdc_chn) is tunnelled
 * into a second vc8000e, so the encoder consumes the reader's buffers (manual
 * copies crash). The output is queued into a ring and served as Annex-B H.264
 * on TCP 5573 with the vendor SPS/PPS prepended.
 *
 * Armed by /data/local/tmp/encstream_on; stops when that file is removed.
 * Writes only /data/local/tmp (stat + log). No /system changes.
 *
 * Optional experiment: /data/local/tmp/encstream_chan overrides the MDC
 * channel name (default zv900_liveview_lcdc_chn). The shipping app clears
 * that file on every start, so the normal route is always the LCDC writeback.
 */
#define NTLOG_PREFIX "es"
#include "natartos_common.h"

#include <OMX_Types.h>
#include <OMX_Core.h>
#include <OMX_Component.h>
#include <OMX_Video.h>
#include <OMX_IVCommon.h>
#include <OMX_Index.h>

typedef void *(*dlsym_fn)(void *handle, const char *name);
typedef void *(*dlopen_fn)(const char *path, int mode);
typedef int (*pthread_create_fn)(unsigned long *, const void *,
                                 void *(*)(void *), void *);

#define RTLD_NOW 2

#define ARM_PATH   "/data/local/tmp/encstream_on"
#define LOCK_PATH  "/data/local/tmp/encstream_lock"
#define STAT_PATH  "/data/local/tmp/encstream.stat"
#define BR_PATH    "/data/local/tmp/encstream_bitrate"
#define CHAN_PATH  "/data/local/tmp/encstream_chan"
#define PORT       5573
#define RING_SIZE  (8 * 1024 * 1024)
#define CHUNK      65536
#define W 1920
#define H 1080
#define STRIDE 2048
#define BITRATE 60000000
#define OUT_BUFS 4

#define CHAN_DEFAULT "zv900_liveview_lcdc_chn"

/* Real vc8000e sequence header (High, level 5.2) measured from the vendor. */
static const unsigned char SPS_PPS[] = {
    0x00, 0x00, 0x00, 0x01, 0x67, 0x64, 0x00, 0x34, 0xac, 0x4d, 0x00, 0xf0,
    0x04, 0x4f, 0xcb, 0x35, 0x01, 0x01, 0x01, 0x40, 0x00, 0x00, 0x03, 0x00,
    0x40, 0x00, 0x00, 0x1e, 0x03, 0xc7, 0x0c, 0xa8,
    0x00, 0x00, 0x00, 0x01, 0x68, 0xee, 0x3c, 0xb0,
};

/* ---- extra syscalls (AArch64) ---- */
#define __NR_socket      198
#define __NR_bind        200
#define __NR_listen      201
#define __NR_accept      202
#define __NR_sendto      206
#define __NR_setsockopt  208
#define __NR_close       57
#define __NR_fcntl       25
#define __NR_unlinkat    35

struct sockaddr_in_t {
    unsigned short sin_family;
    unsigned short sin_port;
    unsigned int sin_addr;
    unsigned char pad[8];
};

struct timeval_t { long tv_sec; long tv_usec; };

static inline long sys_socket(int d, int t, int p) {
    register long x0 __asm__("x0") = d;
    register long x1 __asm__("x1") = t;
    register long x2 __asm__("x2") = p;
    register long x8 __asm__("x8") = __NR_socket;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static inline long sys_bind(int fd, void *a, int l) {
    register long x0 __asm__("x0") = fd;
    register long x1 __asm__("x1") = (long)a;
    register long x2 __asm__("x2") = l;
    register long x8 __asm__("x8") = __NR_bind;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static inline long sys_listen(int fd, int n) {
    register long x0 __asm__("x0") = fd;
    register long x1 __asm__("x1") = n;
    register long x8 __asm__("x8") = __NR_listen;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x8) : "memory");
    return x0;
}

static inline long sys_accept(int fd, void *a, void *l) {
    register long x0 __asm__("x0") = fd;
    register long x1 __asm__("x1") = (long)a;
    register long x2 __asm__("x2") = (long)l;
    register long x8 __asm__("x8") = __NR_accept;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static inline long sys_send(int fd, const void *b, long n, int flags) {
    register long x0 __asm__("x0") = fd;
    register long x1 __asm__("x1") = (long)b;
    register long x2 __asm__("x2") = n;
    register long x3 __asm__("x3") = flags;
    register long x4 __asm__("x4") = 0;
    register long x5 __asm__("x5") = 0;
    register long x8 __asm__("x8") = __NR_sendto;
    __asm__ volatile("svc 0" : "+r"(x0), "+r"(x4), "+r"(x5)
                     : "r"(x1), "r"(x2), "r"(x3), "r"(x8) : "memory");
    return x0;
}

static inline long sys_setsockopt(int fd, int lvl, int name, void *v, int l) {
    register long x0 __asm__("x0") = fd;
    register long x1 __asm__("x1") = lvl;
    register long x2 __asm__("x2") = name;
    register long x3 __asm__("x3") = (long)v;
    register long x4 __asm__("x4") = l;
    register long x8 __asm__("x8") = __NR_setsockopt;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x8) : "memory");
    return x0;
}

static inline long sys_fcntl(int fd, int cmd, long arg) {
    register long x0 __asm__("x0") = fd;
    register long x1 __asm__("x1") = cmd;
    register long x2 __asm__("x2") = arg;
    register long x8 __asm__("x8") = __NR_fcntl;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static inline long sys_unlink(const char *p) {
    register long x0 __asm__("x0") = AT_FDCWD;
    register long x1 __asm__("x1") = (long)p;
    register long x2 __asm__("x2") = 0;
    register long x8 __asm__("x8") = __NR_unlinkat;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static long sys_nanosleep_(long ms) {
    struct timespec_t ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (ms % 1000) * 1000000L;
    return sys_nanosleep(&ts, 0);
}

static void mem_copy(void *dst, const void *src, long n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    for (long i = 0; i < n; i++) d[i] = s[i];
}

static int marker_present(void) {
    return sys_faccessat(AT_FDCWD, ARM_PATH, 0) == 0;
}

/* Small decimal file, e.g. the requested bitrate. */
static long read_int_file(const char *path, long def) {
    int fd = (int)sys_openat(AT_FDCWD, path, 0, 0);
    if (fd < 0) return def;
    char b[24];
    long n = sys_read(fd, b, sizeof(b) - 1);
    sys_close(fd);
    if (n <= 0) return def;
    b[n] = 0;
    long v = 0;
    int any = 0;
    for (long i = 0; i < n; i++) {
        if (b[i] >= '0' && b[i] <= '9') { v = v * 10 + (b[i] - '0'); any = 1; }
        else if (any) break;
    }
    return any ? v : def;
}

/* Optional MDC channel override (experimental; default is the LCDC channel). */
static int read_text_file(const char *path, char *out, int cap) {
    int fd = (int)sys_openat(AT_FDCWD, path, 0, 0);
    if (fd < 0) return 0;
    char b[128];
    long n = sys_read(fd, b, sizeof(b) - 1);
    sys_close(fd);
    if (n <= 0) return 0;
    b[n] = 0;
    int o = 0;
    for (long i = 0; i < n && o < cap - 1; i++) {
        char c = b[i];
        if (c == '\r' || c == '\n' || c == ' ' || c == '\t') break;
        out[o++] = c;
    }
    out[o] = 0;
    return o;
}

static void ver(void *p, unsigned n) {
    OMX_U32 *u = (OMX_U32 *)p;
    u[0] = n;
    OMX_VERSIONTYPE *v = (OMX_VERSIONTYPE *)(u + 1);
    v->s.nVersionMajor = 1; v->s.nVersionMinor = 0;
    v->s.nRevision = 0; v->s.nStep = 0;
}

/* ---- state ---- */
static dlsym_fn g_dlsym;
static OMX_HANDLETYPE g_enc, g_rd;
static OMX_ERRORTYPE (*g_free_handle)(OMX_HANDLETYPE);
static OMX_ERRORTYPE (*g_setup_tunnel)(OMX_HANDLETYPE, OMX_U32,
                                       OMX_HANDLETYPE, OMX_U32);
static volatile int g_enc_done, g_rd_done, g_err;
static volatile int g_running, g_sender_run;
static volatile int g_client_fd = -1;
static volatile long g_frames, g_bytes, g_dropped, g_sent;
static volatile int g_lock;
static OMX_BUFFERHEADERTYPE *g_ob[OUT_BUFS];
static int g_no;
static pthread_create_fn g_pcreate;

static unsigned char g_ring[RING_SIZE];
static volatile long g_head, g_tail;
static volatile int g_wait_idr;

static void lock(void) {
    while (__sync_lock_test_and_set(&g_lock, 1)) __asm__ volatile("yield");
}
static void unlock(void) { __sync_lock_release(&g_lock); }

static void put_stat(int client) {
    char buf[160];
    int n = 0;
    const char *k[] = { "client=", "frames=", "bytes=", "dropped=", "sent=" };
    long v[5];
    v[0] = client; v[1] = g_frames; v[2] = g_bytes; v[3] = g_dropped; v[4] = g_sent;
    for (int i = 0; i < 5; i++) {
        for (const char *p = k[i]; *p; p++) buf[n++] = *p;
        char tmp[20];
        int t = 0;
        long x = v[i] < 0 ? 0 : v[i];
        if (!x) tmp[t++] = '0';
        while (x > 0) { tmp[t++] = (char)('0' + (x % 10)); x /= 10; }
        while (t > 0) buf[n++] = tmp[--t];
        buf[n++] = ' ';
    }
    buf[n++] = '\n';
    int fd = (int)sys_openat(AT_FDCWD, STAT_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) { sys_write_raw(fd, buf, n); sys_close(fd); }
}

static OMX_ERRORTYPE on_event(OMX_HANDLETYPE h, OMX_PTR a, OMX_EVENTTYPE e,
                              OMX_U32 d1, OMX_U32 d2, OMX_PTR ed) {
    (void)a; (void)d2; (void)ed;
    if (e == OMX_EventCmdComplete && d1 == OMX_CommandStateSet) {
        if (h == g_enc) g_enc_done = 1;
        else if (h == g_rd) g_rd_done = 1;
    }
    if (e == OMX_EventError) { g_err = (int)d1; NTLOG_INT("event error=", (int)d1); }
    return OMX_ErrorNone;
}

static OMX_ERRORTYPE on_empty(OMX_HANDLETYPE h, OMX_PTR a, OMX_BUFFERHEADERTYPE *b) {
    (void)h; (void)a; (void)b;
    return OMX_ErrorNone;
}

static OMX_ERRORTYPE on_fill(OMX_HANDLETYPE h, OMX_PTR a, OMX_BUFFERHEADERTYPE *b) {
    (void)a;
    if (b->nFilledLen) {
        long len = (long)b->nFilledLen;
        const unsigned char *p = b->pBuffer + b->nOffset;
        int is_idr = 0;
        if (len >= 5 && p[0] == 0 && p[1] == 0 && p[2] == 0 && p[3] == 1)
            is_idr = ((p[4] & 0x1F) == 5);
        else if (len >= 4 && p[0] == 0 && p[1] == 0 && p[2] == 1)
            is_idr = ((p[3] & 0x1F) == 5);
        g_frames++;
        g_bytes += len;
        if (g_client_fd >= 0 && (!g_wait_idr || is_idr)) {
            if (is_idr) g_wait_idr = 0;
            lock();
            long need = len + (is_idr ? (long)sizeof(SPS_PPS) : 0);
            long used = g_head - g_tail;
            if (used + need <= RING_SIZE) {
                long pos = g_head % RING_SIZE;
                if (is_idr) {
                    long first = RING_SIZE - pos;
                    if (first > (long)sizeof(SPS_PPS)) first = sizeof(SPS_PPS);
                    mem_copy(g_ring + pos, SPS_PPS, first);
                    if ((long)sizeof(SPS_PPS) > first)
                        mem_copy(g_ring, SPS_PPS + first,
                                 sizeof(SPS_PPS) - first);
                    g_head += sizeof(SPS_PPS);
                    pos = g_head % RING_SIZE;
                }
                long first = RING_SIZE - pos;
                if (first > len) first = len;
                mem_copy(g_ring + pos, p, first);
                if (len > first) mem_copy(g_ring, p + first, len - first);
                g_head += len;
            } else {
                g_dropped++;
            }
            unlock();
        }
    }
    OMX_FillThisBuffer(h, b);
    return OMX_ErrorNone;
}

static OMX_CALLBACKTYPE g_cbs = { on_event, on_empty, on_fill };

static int send_all(int fd, const unsigned char *p, long n) {
    long off = 0;
    while (off < n) {
        long w = sys_send(fd, p + off, n - off, 0x4000 /* MSG_NOSIGNAL */);
        if (w <= 0) return 0;
        off += w;
        g_sent += w;
    }
    return 1;
}

static void *sender_worker(void *arg) {
    (void)arg;
    static unsigned char chunk[CHUNK];
    long last_stat = 0;
    while (g_sender_run) {
        int fd = g_client_fd;
        if (fd < 0) { sys_nanosleep_(10); continue; }
        long n = 0;
        lock();
        long used = g_head - g_tail;
        if (used > CHUNK) used = CHUNK;
        if (used > 0) {
            long pos = g_tail % RING_SIZE;
            long first = RING_SIZE - pos;
            if (first > used) first = used;
            mem_copy(chunk, g_ring + pos, first);
            if (used > first) mem_copy(chunk + first, g_ring, used - first);
            g_tail += used;
            n = used;
        }
        unlock();
        if (!n) { sys_nanosleep_(2); continue; }
        if (!send_all(fd, chunk, n)) {
            NTLOG("client send failed, closing");
            sys_close(fd);
            g_client_fd = -1;
        }
        long now = g_frames / 120;
        if (now != last_stat) { last_stat = now; put_stat(g_client_fd >= 0); }
    }
    return 0;
}

static void reset_ring(void) {
    lock();
    g_head = 0;
    g_tail = 0;
    unlock();
}

static int wait_flag(volatile int *f, int ms) {
    for (int i = 0; i < ms / 10 && !*f && !g_err; i++) sys_nanosleep_(10);
    return *f;
}

/* ---- graph: LCDC reader tunnelled into a second vc8000e ---- */
static int omx_start(void) {
    long br = read_int_file(BR_PATH, BITRATE);
    if (br < 5000000) br = 5000000;
    if (br > 60000000) br = 60000000;
    NTLOG_INT("bitrate=", (int)br);
    dlopen_fn pdlopen = (dlopen_fn)g_dlsym(RTLD_DEFAULT, "dlopen");
    dlsym_fn pdlsym = (dlsym_fn)g_dlsym(RTLD_DEFAULT, "dlsym");
    if (!pdlopen || !pdlsym) { NTLOG("no dlopen"); return 0; }
    void *core = pdlopen("libOmxCore.so", RTLD_NOW);
    if (!core) { NTLOG("no core"); return 0; }
    OMX_ERRORTYPE (*init)(void) = (OMX_ERRORTYPE (*)(void))pdlsym(core, "OMX_Init");
    OMX_ERRORTYPE (*get)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR, OMX_CALLBACKTYPE *) =
        (OMX_ERRORTYPE (*)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR, OMX_CALLBACKTYPE *))
        pdlsym(core, "OMX_GetHandle");
    if (!init || !get) { NTLOG("no core entry"); return 0; }
    g_free_handle = (OMX_ERRORTYPE (*)(OMX_HANDLETYPE))pdlsym(core, "OMX_FreeHandle");
    g_setup_tunnel = (OMX_ERRORTYPE (*)(OMX_HANDLETYPE, OMX_U32,
                                        OMX_HANDLETYPE, OMX_U32))
        pdlsym(core, "OMX_SetupTunnel");
    init();

    OMX_ERRORTYPE e = get(&g_enc, "OMX.dji.video_encoder.avc.vc8000e", 0, &g_cbs);
    NTLOG_INT("enc=", (int)e);
    if (e != OMX_ErrorNone || !g_enc) { g_enc = 0; return 0; }

    OMX_PARAM_PORTDEFINITIONTYPE pd;
    for (OMX_U32 p = 0; p < 2; p++) {
        for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
        ver(&pd, sizeof(pd)); pd.nPortIndex = p;
        OMX_GetParameter(g_enc, OMX_IndexParamPortDefinition, &pd);
        if (pd.eDir == OMX_DirInput) {
            pd.format.video.nFrameWidth = W;
            pd.format.video.nFrameHeight = H;
            pd.format.video.nStride = STRIDE;
            pd.format.video.nSliceHeight = H;
            pd.format.video.xFramerate = 60 << 16;
            pd.format.video.eColorFormat = OMX_COLOR_FormatYUV420SemiPlanar;
            pd.format.video.eCompressionFormat = OMX_VIDEO_CodingUnused;
            pd.nBufferCountActual = OUT_BUFS;
        } else {
            pd.format.video.eCompressionFormat = OMX_VIDEO_CodingAVC;
            pd.format.video.nFrameWidth = W;
            pd.format.video.nFrameHeight = H;
            pd.format.video.nBitrate = (OMX_U32)br;
            pd.format.video.xFramerate = 60 << 16;
            pd.nBufferCountActual = OUT_BUFS;
        }
        NTLOG_INT(p == 0 ? "enc in set=" : "enc out set=",
                  (int)OMX_SetParameter(g_enc, OMX_IndexParamPortDefinition, &pd));
    }

    /* mode 0 = storage (pipe builder map: storage 0, liveview 1) */
    OMX_PARAM_U32TYPE u32;
    for (unsigned i = 0; i < sizeof(u32); i++) ((unsigned char *)&u32)[i] = 0;
    ver(&u32, sizeof(u32));
    u32.nPortIndex = 1;
    u32.nU32 = 0;
    NTLOG_INT("mode0=", (int)OMX_SetParameter(
        g_enc, (OMX_INDEXTYPE)0x7f000026, &u32));

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = 1;
    OMX_GetParameter(g_enc, OMX_IndexParamPortDefinition, &pd);
    for (int i = 0; i < OUT_BUFS; i++) {
        OMX_BUFFERHEADERTYPE *bh = 0;
        if (OMX_AllocateBuffer(g_enc, &bh, 1, 0, pd.nBufferSize) != OMX_ErrorNone) break;
        g_ob[g_no++] = bh;
    }
    NTLOG_INT("out bufs=", g_no);
    if (!g_no) return 0;

    e = get(&g_rd, "OMX.dji.video_reader.mdc", 0, &g_cbs);
    NTLOG_INT("rd=", (int)e);
    if (e != OMX_ErrorNone || !g_rd) { g_rd = 0; return 0; }

    static unsigned char uri_buf[512];
    for (unsigned i = 0; i < sizeof(uri_buf); i++) uri_buf[i] = 0;
    OMX_PARAM_CONTENTURITYPE *uri = (OMX_PARAM_CONTENTURITYPE *)uri_buf;
    char chan[96];
    if (read_text_file(CHAN_PATH, chan, sizeof(chan)) <= 0)
        natartos_strcpy(chan, CHAN_DEFAULT);
    NTLOG(chan);
    static char json[256];
    const char *pre = "{\"channel_id\":1,\"device\":\"local_mdc\",\"name\":\"";
    const char *post = "\",\"type\":0}";
    int jl = 0;
    for (const char *p = pre; *p; p++) json[jl++] = *p;
    for (const char *p = chan; *p && jl < 200; p++) json[jl++] = *p;
    for (const char *p = post; *p && jl < 250; p++) json[jl++] = *p;
    json[jl] = 0;
    uri->nSize = sizeof(OMX_PARAM_CONTENTURITYPE) + jl;
    uri->nVersion.s.nVersionMajor = 1;
    for (int i = 0; i <= jl; i++) uri->contentURI[i] = (OMX_U8)json[i];
    NTLOG_INT("uri=", (int)OMX_SetParameter(g_rd, OMX_IndexParamContentURI, uri));

    OMX_U32 rd_port = 0;
    int found = 0;
    for (OMX_U32 p = 0; p < 3; p++) {
        for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
        ver(&pd, sizeof(pd)); pd.nPortIndex = p;
        if (OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd) != OMX_ErrorNone) continue;
        if (pd.eDir == OMX_DirOutput) { rd_port = p; found = 1; break; }
    }
    if (!found) { NTLOG("no reader port"); return 0; }

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = rd_port;
    OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd);
    NTLOG_INT("rd w=", (int)pd.format.video.nFrameWidth);
    NTLOG_INT("rd h=", (int)pd.format.video.nFrameHeight);
    NTLOG_INT("rd stride=", (int)pd.format.video.nStride);
    NTLOG_INT("rd slice=", (int)pd.format.video.nSliceHeight);
    NTLOG_INT("rd fmt=", (int)pd.format.video.eColorFormat);
    NTLOG_INT("rd bufsize=", (int)pd.nBufferSize);
    pd.format.video.nFrameWidth = W;
    pd.format.video.nFrameHeight = H;
    pd.format.video.nStride = STRIDE;
    pd.format.video.nSliceHeight = H;
    pd.format.video.xFramerate = 60 << 16;
    pd.format.video.eColorFormat = OMX_COLOR_FormatYUV420SemiPlanar;
    pd.nBufferCountActual = 4;
    NTLOG_INT("rd set=", (int)OMX_SetParameter(g_rd, OMX_IndexParamPortDefinition, &pd));

    if (!g_setup_tunnel) { NTLOG("no setup tunnel"); return 0; }
    NTLOG_INT("tunnel=", (int)g_setup_tunnel(g_rd, rd_port, g_enc, 0));

    g_enc_done = 0; g_rd_done = 0; g_err = 0;
    OMX_SendCommand(g_enc, OMX_CommandStateSet, OMX_StateIdle, 0);
    wait_flag(&g_enc_done, 3000);
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateIdle, 0);
    wait_flag(&g_rd_done, 3000);
    NTLOG_INT("idle enc=", g_enc_done);
    NTLOG_INT("idle rd=", g_rd_done);
    if (!g_enc_done || !g_rd_done) return 0;

    g_enc_done = 0; g_rd_done = 0; g_err = 0;
    OMX_SendCommand(g_enc, OMX_CommandStateSet, OMX_StateExecuting, 0);
    wait_flag(&g_enc_done, 3000);
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateExecuting, 0);
    wait_flag(&g_rd_done, 3000);
    NTLOG_INT("exec enc=", g_enc_done);
    NTLOG_INT("exec rd=", g_rd_done);
    for (int i = 0; i < g_no; i++) OMX_FillThisBuffer(g_enc, g_ob[i]);
    return (g_enc_done && g_rd_done);
}

static void omx_stop(void) {
    if (g_rd) {
        g_rd_done = 0;
        OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateIdle, 0);
        wait_flag(&g_rd_done, 1000);
        if (g_free_handle) g_free_handle(g_rd);
        g_rd = 0;
    }
    if (g_enc) {
        g_enc_done = 0;
        OMX_SendCommand(g_enc, OMX_CommandStateSet, OMX_StateIdle, 0);
        wait_flag(&g_enc_done, 1500);
        for (int i = 0; i < g_no; i++) {
            if (g_ob[i]) OMX_FreeBuffer(g_enc, 1, g_ob[i]);
            g_ob[i] = 0;
        }
        g_no = 0;
        if (g_free_handle) g_free_handle(g_enc);
        g_enc = 0;
    }
    NTLOG("graph closed");
}

static void *mod_worker(void *arg) {
    (void)arg;
    int listen_fd = -1;
    int sender_tid = 0;
    int sender_started = 0;

    for (;;) {
        int armed = marker_present();

        if (!armed) {
            if (g_running) {
                NTLOG("disarmed, stopping");
                g_sender_run = 0;
                if (sender_started) { sys_nanosleep_(50); sender_started = 0; }
                if (g_client_fd >= 0) { sys_close(g_client_fd); g_client_fd = -1; }
                omx_stop();
                if (listen_fd >= 0) { sys_close(listen_fd); listen_fd = -1; }
                put_stat(0);
                g_running = 0;
                sys_unlink(LOCK_PATH);
            }
            sys_nanosleep_(200);
            continue;
        }

        if (!g_running) {
            int lf = (int)sys_openat(AT_FDCWD, LOCK_PATH,
                                     0xC1 /* WRONLY|CREAT|EXCL */, 0644);
            if (lf < 0) { NTLOG("duplicate instance, exit"); return 0; }
            sys_close(lf);
            NTLOG("armed, starting");
            reset_ring();
            g_frames = g_bytes = g_dropped = g_sent = 0;
            if (!omx_start()) {
                NTLOG("omx start failed");
                omx_stop();
                sys_unlink(ARM_PATH);
                sys_unlink(LOCK_PATH);
                sys_nanosleep_(500);
                continue;
            }
            g_sender_run = 1;
            if (!g_pcreate((unsigned long *)&sender_tid, 0,
                           (void *(*)(void *))sender_worker, 0)) {
                sender_started = 1;
            } else {
                NTLOG("sender thread failed");
                g_sender_run = 0;
                omx_stop();
                sys_unlink(ARM_PATH);
                sys_unlink(LOCK_PATH);
                sys_nanosleep_(500);
                continue;
            }

            listen_fd = (int)sys_socket(2 /*AF_INET*/, 1 /*SOCK_STREAM*/, 0);
            if (listen_fd < 0) { NTLOG("socket failed"); }
            else {
                int one = 1;
                sys_setsockopt(listen_fd, 1, 2 /*SO_REUSEADDR*/, &one, 4);
                struct sockaddr_in_t sa;
                for (unsigned i = 0; i < sizeof(sa); i++) ((unsigned char *)&sa)[i] = 0;
                sa.sin_family = 2;
                sa.sin_port = (unsigned short)((PORT >> 8) | ((PORT & 0xff) << 8));
                sa.sin_addr = 0;
                if (sys_bind(listen_fd, &sa, sizeof(sa)) != 0) {
                    NTLOG("bind failed");
                    sys_close(listen_fd);
                    listen_fd = -1;
                } else {
                    sys_listen(listen_fd, 2);
                    sys_fcntl(listen_fd, 4 /*F_SETFL*/, 0x800 /*O_NONBLOCK*/);
                    NTLOG_INT("listening on", PORT);
                }
            }
            g_running = 1;
        }

        if (listen_fd >= 0 && g_client_fd < 0) {
            int fd = (int)sys_accept(listen_fd, 0, 0);
            if (fd >= 0) {
                struct timeval_t tv;
                tv.tv_sec = 1; tv.tv_usec = 0;
                sys_setsockopt(fd, 1, 20 /*SO_SNDTIMEO*/, &tv, sizeof(tv));
                int nodelay = 1;
                sys_setsockopt(fd, 6 /*IPPROTO_TCP*/, 1 /*TCP_NODELAY*/,
                               &nodelay, 4);
                lock();
                g_head = 0;
                g_tail = 0;
                unlock();
                g_wait_idr = 1;   /* start the client on the next IDR */
                g_client_fd = fd;
                NTLOG("client connected");
                put_stat(1);
            }
        }

        sys_nanosleep_(20);
    }
    return 0;
}

/* ---- module entry ---- */
int natartos_mod_init(void *(*loader_dlsym)(void *, const char *)) {
    g_dlsym = (dlsym_fn)loader_dlsym;
    g_pcreate = (pthread_create_fn)g_dlsym(RTLD_DEFAULT, "pthread_create");
    if (!g_pcreate) return 1;
    unsigned long tid;
    if (g_pcreate(&tid, 0, (void *(*)(void *))mod_worker, 0)) return 1;
    return 0;
}
