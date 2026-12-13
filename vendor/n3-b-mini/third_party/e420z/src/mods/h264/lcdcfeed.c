/*
 * n3lcdcfeed - feed the LCDC writeback YUV into the vendor direct VENC tool.
 *
 * Reader OMX.dji.video_reader.mdc on zv900_liveview_lcdc_chn writes each
 * 1920x1080 YUV420SP frame (stride 2048) to /data/local/tmp/lcdc.fifo.
 * e3t_venc_test reads that FIFO on a separate /dev/venc core and writes H.264
 * to /data/local/tmp/lcdc_out.fifo, which the app serves on TCP 5573.
 *
 * No OMX encoder is opened here, so it does not collide with the goggles'
 * background Graph1 recorder/encoder.
 *
 * Armed by /data/local/tmp/lcdcfeed_on; stops when that file is removed.
 * Writes only /data/local/tmp. No /system changes.
 */
#define NTLOG_PREFIX "lf"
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
#define ARM_PATH   "/data/local/tmp/lcdcfeed_on"
#define FIFO_PATH  "/data/local/tmp/lcdc.fifo"
#define STAT_PATH  "/data/local/tmp/lcdcfeed.stat"
#define W 1920
#define H 1080
#define STRIDE 2048

#define __NR_unlinkat 35
static inline long sys_unlink(const char *p) {
    register long x0 __asm__("x0") = AT_FDCWD;
    register long x1 __asm__("x1") = (long)p;
    register long x2 __asm__("x2") = 0;
    register long x8 __asm__("x8") = __NR_unlinkat;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

static OMX_HANDLETYPE g_rd;
static OMX_BUFFERHEADERTYPE *g_bufs[8];
static int g_nbuf;
static OMX_U32 g_port;
static volatile int g_stop, g_idle, g_exec, g_err;
static volatile int g_frames, g_bytes;
static int g_fifo = -1;
static OMX_ERRORTYPE (*g_free_handle)(OMX_HANDLETYPE);
static dlsym_fn g_dlsym;
static pthread_create_fn g_pcreate;

static void ver(void *p, unsigned n) {
    OMX_U32 *u = (OMX_U32 *)p;
    u[0] = n;
    OMX_VERSIONTYPE *v = (OMX_VERSIONTYPE *)(u + 1);
    v->s.nVersionMajor = 1; v->s.nVersionMinor = 0;
    v->s.nRevision = 0; v->s.nStep = 0;
}

static char *app_str(char *p, const char *s) { while (*s) *p++ = *s++; return p; }
static char *app_int(char *p, int v) {
    char d[12]; int i = 0;
    if (v < 0) { *p++ = '-'; v = -v; }
    if (!v) d[i++] = '0';
    while (v > 0) { d[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i > 0) *p++ = d[--i];
    return p;
}

static void put_stat(void) {
    char b[120]; char *p = b;
    p = app_str(p, "frames="); p = app_int(p, g_frames);
    p = app_str(p, " bytes="); p = app_int(p, g_bytes);
    p = app_str(p, " err="); p = app_int(p, g_err);
    *p++ = '\n';
    int fd = (int)sys_openat(AT_FDCWD, STAT_PATH,
                             O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) { sys_write_raw(fd, b, p - b); sys_close(fd); }
}

static int wait_flag(volatile int *f, int ms) {
    for (int i = 0; i < ms / 10 && !*f && !g_err; i++) sys_nanosleep_ms(10);
    return *f;
}

static OMX_ERRORTYPE on_event(OMX_HANDLETYPE h, OMX_PTR a, OMX_EVENTTYPE e,
                              OMX_U32 d1, OMX_U32 d2, OMX_PTR ed) {
    (void)h; (void)a; (void)ed;
    if (e == OMX_EventCmdComplete && d1 == OMX_CommandStateSet) {
        if (d2 == OMX_StateIdle) g_idle = 1;
        if (d2 == OMX_StateExecuting) g_exec = 1;
    }
    if (e == OMX_EventError) { g_err = (int)d1; NTLOG_INT("event error=", (int)d1); }
    return OMX_ErrorNone;
}

static OMX_ERRORTYPE on_empty(OMX_HANDLETYPE h, OMX_PTR a,
                              OMX_BUFFERHEADERTYPE *b) {
    (void)h; (void)a; (void)b;
    return OMX_ErrorNone;
}

static OMX_ERRORTYPE on_fill(OMX_HANDLETYPE h, OMX_PTR a,
                             OMX_BUFFERHEADERTYPE *b) {
    (void)a;
    long len = (long)b->nFilledLen;
    if (len > 0 && g_fifo >= 0) {
        const unsigned char *p = b->pBuffer + b->nOffset;
        long off = 0;
        while (off < len && !g_stop) {
            long n = sys_write_raw(g_fifo, p + off, len - off);
            if (n <= 0) { g_err = -10; break; }
            off += n;
        }
        if (off > 0) { g_frames++; g_bytes += (int)off; }
        if ((g_frames % 60) == 0) NTLOG_INT("frames=", g_frames);
    }
    if (!g_stop && !g_err) OMX_FillThisBuffer(h, b);
    return OMX_ErrorNone;
}

static OMX_CALLBACKTYPE g_cbs = { on_event, on_empty, on_fill };

static int omx_start(void) {
    dlopen_fn pdlopen = (dlopen_fn)g_dlsym(RTLD_DEFAULT, "dlopen");
    dlsym_fn pdlsym = (dlsym_fn)g_dlsym(RTLD_DEFAULT, "dlsym");
    if (!pdlopen || !pdlsym) { g_err = -1; return 0; }
    void *core = pdlopen("libOmxCore.so", RTLD_NOW);
    if (!core) { g_err = -2; return 0; }
    OMX_ERRORTYPE (*init)(void) = (OMX_ERRORTYPE (*)(void))pdlsym(core, "OMX_Init");
    OMX_ERRORTYPE (*get)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR,
                         OMX_CALLBACKTYPE *) =
        (OMX_ERRORTYPE (*)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR,
                           OMX_CALLBACKTYPE *))pdlsym(core, "OMX_GetHandle");
    g_free_handle = (OMX_ERRORTYPE (*)(OMX_HANDLETYPE))
        pdlsym(core, "OMX_FreeHandle");
    if (!init || !get || !g_free_handle) { g_err = -3; return 0; }
    init();

    OMX_ERRORTYPE e = get(&g_rd, "OMX.dji.video_reader.mdc", 0, &g_cbs);
    NTLOG_INT("rd=", (int)e);
    if (e != OMX_ErrorNone || !g_rd) { g_err = (int)e; g_rd = 0; return 0; }

    static unsigned char uri_buf[512];
    for (unsigned i = 0; i < sizeof(uri_buf); i++) uri_buf[i] = 0;
    OMX_PARAM_CONTENTURITYPE *uri = (OMX_PARAM_CONTENTURITYPE *)uri_buf;
    const char *json = "{\"channel_id\":1,\"device\":\"local_mdc\","
                       "\"name\":\"zv900_liveview_lcdc_chn\",\"type\":0}";
    int jl = 0; while (json[jl]) jl++;
    uri->nSize = sizeof(OMX_PARAM_CONTENTURITYPE) + jl;
    uri->nVersion.s.nVersionMajor = 1;
    for (int i = 0; i <= jl; i++) uri->contentURI[i] = (OMX_U8)json[i];
    NTLOG_INT("uri=", (int)OMX_SetParameter(g_rd, OMX_IndexParamContentURI, uri));

    OMX_PARAM_PORTDEFINITIONTYPE pd;
    int found = 0;
    for (OMX_U32 p = 0; p < 3; p++) {
        for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
        ver(&pd, sizeof(pd)); pd.nPortIndex = p;
        if (OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd) !=
            OMX_ErrorNone) continue;
        if (pd.eDir == OMX_DirOutput) { g_port = p; found = 1; break; }
    }
    if (!found) { g_err = -4; NTLOG("no reader port"); return 0; }

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = g_port;
    OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd);
    NTLOG_INT("w=", (int)pd.format.video.nFrameWidth);
    NTLOG_INT("h=", (int)pd.format.video.nFrameHeight);
    NTLOG_INT("stride=", (int)pd.format.video.nStride);
    NTLOG_INT("fmt=", (int)pd.format.video.eColorFormat);
    NTLOG_INT("size=", (int)pd.nBufferSize);
    pd.format.video.nFrameWidth = W;
    pd.format.video.nFrameHeight = H;
    pd.format.video.nStride = STRIDE;
    pd.format.video.nSliceHeight = H;
    pd.format.video.xFramerate = 60 << 16;
    pd.format.video.eColorFormat = OMX_COLOR_FormatYUV420SemiPlanar;
    pd.nBufferCountActual = 4;
    if (pd.nBufferCountMin > 4) pd.nBufferCountActual = pd.nBufferCountMin;
    NTLOG_INT("set=", (int)OMX_SetParameter(g_rd,
                                             OMX_IndexParamPortDefinition, &pd));

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = g_port;
    OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd);
    int want = (int)pd.nBufferCountActual;
    if (want > 8) want = 8;
    for (int i = 0; i < want; i++) {
        OMX_BUFFERHEADERTYPE *bh = 0;
        if (OMX_AllocateBuffer(g_rd, &bh, g_port, 0, pd.nBufferSize) !=
            OMX_ErrorNone) break;
        g_bufs[g_nbuf++] = bh;
    }
    NTLOG_INT("bufs=", g_nbuf);
    if (!g_nbuf) { g_err = -5; return 0; }

    g_idle = g_exec = 0;
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateIdle, 0);
    wait_flag(&g_idle, 3000);
    NTLOG_INT("idle=", g_idle);
    if (!g_idle) { g_err = g_err ? g_err : -6; return 0; }
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateExecuting, 0);
    wait_flag(&g_exec, 3000);
    NTLOG_INT("exec=", g_exec);
    if (!g_exec) { g_err = g_err ? g_err : -7; return 0; }

    for (int i = 0; i < g_nbuf; i++) OMX_FillThisBuffer(g_rd, g_bufs[i]);
    return 1;
}

static void omx_stop(void) {
    g_stop = 1;
    if (!g_rd) return;
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateIdle, 0);
    sys_nanosleep_ms(300);
    for (int i = 0; i < g_nbuf; i++)
        if (g_bufs[i]) { OMX_FreeBuffer(g_rd, g_port, g_bufs[i]); g_bufs[i] = 0; }
    g_nbuf = 0;
    if (g_free_handle) g_free_handle(g_rd);
    g_rd = 0;
    NTLOG("graph closed");
}

static int marker_present(void) {
    return sys_faccessat(AT_FDCWD, ARM_PATH, 0) == 0;
}

static void *worker(void *arg) {
    (void)arg;
    int ticks = 0;
    for (;;) {
        if (!marker_present()) {
            if (g_rd || g_fifo >= 0) {
                g_stop = 1;
                sys_nanosleep_ms(150);
                if (g_fifo >= 0) { sys_close(g_fifo); g_fifo = -1; }
                omx_stop();
                put_stat();
                NTLOG("disarmed");
            }
            sys_nanosleep_ms(200);
            continue;
        }
        if (!g_rd && g_fifo < 0) {
            NTLOG("armed, opening fifo");
            g_frames = g_bytes = g_err = 0;
            g_stop = 0;
            /* Blocks until e3t_venc_test opens the read side. */
            g_fifo = (int)sys_openat(AT_FDCWD, FIFO_PATH, O_WRONLY, 0);
            if (g_fifo < 0) {
                NTLOG_INT("fifo open=", g_fifo);
                sys_nanosleep_ms(500);
                continue;
            }
            if (!omx_start()) {
                NTLOG("omx start failed");
                sys_close(g_fifo); g_fifo = -1;
                omx_stop();
                sys_nanosleep_ms(500);
                continue;
            }
            NTLOG("streaming");
        }
        /* Publish counters about once a second so the PC sees live fps. */
        if (++ticks >= 10) { ticks = 0; put_stat(); }
        sys_nanosleep_ms(100);
    }
    return 0;
}

int natartos_mod_init(void *(*loader_dlsym)(void *, const char *)) {
    g_dlsym = (dlsym_fn)loader_dlsym;
    g_pcreate = (pthread_create_fn)g_dlsym(RTLD_DEFAULT, "pthread_create");
    if (!g_pcreate) return 1;
    unsigned long tid;
    if (g_pcreate(&tid, 0, (void *(*)(void *))worker, 0)) return 1;
    return 0;
}
