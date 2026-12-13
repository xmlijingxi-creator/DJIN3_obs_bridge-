/*
 * lcdcprobe - open OMX.dji.video_reader.lcdc (the LCDC video plane) and report
 * its ports and frame flow. Read-only; no display writes.
 */
#define NTLOG_PREFIX "lcdc"
#include "natartos_common.h"

#include <OMX_Types.h>
#include <OMX_Core.h>
#include <OMX_Component.h>
#include <OMX_Video.h>
#include <OMX_IVCommon.h>
#include <OMX_Index.h>

typedef void *(*dlsym_fn)(void *, const char *);
typedef void *(*dlopen_fn)(const char *, int);
typedef int (*pthread_create_fn)(unsigned long *, const void *, void *(*)(void *), void *);

#define RTLD_NOW 2
#define ARM_PATH "/data/local/tmp/lcdc_on"

static dlsym_fn g_dlsym;
static OMX_HANDLETYPE g_rd;
static OMX_ERRORTYPE (*g_free)(OMX_HANDLETYPE);
static volatile int g_state, g_err;
static volatile long g_frames, g_bytes;
static OMX_BUFFERHEADERTYPE *g_bufs[8];
static int g_n;

static void ver(void *p, unsigned n) {
    OMX_U32 *u = (OMX_U32 *)p;
    u[0] = n;
    OMX_VERSIONTYPE *v = (OMX_VERSIONTYPE *)(u + 1);
    v->s.nVersionMajor = 1; v->s.nVersionMinor = 0;
    v->s.nRevision = 0; v->s.nStep = 0;
}

static OMX_ERRORTYPE ev(OMX_HANDLETYPE h, OMX_PTR a, OMX_EVENTTYPE e,
                        OMX_U32 d1, OMX_U32 d2, OMX_PTR ed) {
    (void)h; (void)a; (void)d2; (void)ed;
    if (e == OMX_EventCmdComplete && d1 == OMX_CommandStateSet) g_state = 1;
    if (e == OMX_EventError) { g_err = (int)d1; NTLOG_INT("err=", (int)d1); }
    return OMX_ErrorNone;
}
static OMX_ERRORTYPE empty_cb(OMX_HANDLETYPE h, OMX_PTR a, OMX_BUFFERHEADERTYPE *b) {
    (void)h; (void)a; (void)b; return OMX_ErrorNone;
}
static OMX_ERRORTYPE fill_cb(OMX_HANDLETYPE h, OMX_PTR a, OMX_BUFFERHEADERTYPE *b) {
    (void)a;
    if (b->nFilledLen) {
        g_frames++;
        g_bytes += (long)b->nFilledLen;
        if (g_frames == 1) {
            unsigned long s = 0;
            long n = (long)b->nFilledLen;
            for (long i = 0; i < n; i += 997) s += b->pBuffer[b->nOffset + i];
            NTLOG_INT("first len=", (int)n);
            NTLOG_INT("  sum=", (int)(s & 0x7FFFFFFF));
            NTLOG_INT("  off=", (int)b->nOffset);
        }
    }
    OMX_FillThisBuffer(h, b);
    return OMX_ErrorNone;
}
static OMX_CALLBACKTYPE g_cbs = { ev, empty_cb, fill_cb };

static void worker(void) {
    int w = 0;
    while (w < 1800) {
        if (sys_faccessat(AT_FDCWD, ARM_PATH, 0) == 0) break;
        struct timespec_t t = { 0, 100000000 }; sys_nanosleep(&t, 0); w++;
    }
    if (w >= 1800) return;
    NTLOG("armed");

    dlopen_fn pdl = (dlopen_fn)g_dlsym(RTLD_DEFAULT, "dlopen");
    dlsym_fn pds = (dlsym_fn)g_dlsym(RTLD_DEFAULT, "dlsym");
    void *core = pdl ? pdl("libOmxCore.so", RTLD_NOW) : 0;
    if (!core) { NTLOG("no core"); return; }
    OMX_ERRORTYPE (*init)(void) = (OMX_ERRORTYPE (*)(void))pds(core, "OMX_Init");
    OMX_ERRORTYPE (*get)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR, OMX_CALLBACKTYPE *) =
        (OMX_ERRORTYPE (*)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR, OMX_CALLBACKTYPE *))
        pds(core, "OMX_GetHandle");
    g_free = (OMX_ERRORTYPE (*)(OMX_HANDLETYPE))pds(core, "OMX_FreeHandle");
    if (!init || !get) { NTLOG("no entry"); return; }
    init();

    OMX_ERRORTYPE e = get(&g_rd, "OMX.dji.video_reader.lcdc", 0, &g_cbs);
    NTLOG_INT("reader=", (int)e);
    if (e != OMX_ErrorNone || !g_rd) return;

    OMX_PARAM_PORTDEFINITIONTYPE pd;
    OMX_U32 out = 0;
    for (OMX_U32 p = 0; p < 4; p++) {
        for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
        ver(&pd, sizeof(pd)); pd.nPortIndex = p;
        OMX_ERRORTYPE r = OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd);
        if (r != OMX_ErrorNone) { NTLOG_INT("port err=", (int)p); continue; }
        NTLOG_INT("port=", (int)p);
        NTLOG_INT("  dir=", (int)pd.eDir);
        NTLOG_INT("  size=", (int)pd.nBufferSize);
        NTLOG_INT("  w=", (int)pd.format.video.nFrameWidth);
        NTLOG_INT("  h=", (int)pd.format.video.nFrameHeight);
        NTLOG_INT("  stride=", (int)pd.format.video.nStride);
        NTLOG_INT("  slice=", (int)pd.format.video.nSliceHeight);
        NTLOG_INT("  color=", (int)pd.format.video.eColorFormat);
        if (pd.eDir == OMX_DirOutput) out = p;
    }

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = out;
    OMX_GetParameter(g_rd, OMX_IndexParamPortDefinition, &pd);
    int want = (int)pd.nBufferCountActual;
    if (want < 2) want = 2;
    if (want > 8) want = 8;
    for (int i = 0; i < want; i++) {
        OMX_BUFFERHEADERTYPE *b = 0;
        if (OMX_AllocateBuffer(g_rd, &b, out, 0, pd.nBufferSize) != OMX_ErrorNone) break;
        g_bufs[g_n++] = b;
    }
    NTLOG_INT("bufs=", g_n);
    if (!g_n) return;

    g_state = 0; g_err = 0;
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateIdle, 0);
    for (int i = 0; i < 300 && !g_state && !g_err; i++) { struct timespec_t t={0,10000000}; sys_nanosleep(&t,0); }
    NTLOG_INT("idle=", g_state);
    if (!g_state) return;
    g_state = 0; g_err = 0;
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateExecuting, 0);
    for (int i = 0; i < 300 && !g_state && !g_err; i++) { struct timespec_t t={0,10000000}; sys_nanosleep(&t,0); }
    NTLOG_INT("exec=", g_state);
    for (int i = 0; i < g_n; i++) OMX_FillThisBuffer(g_rd, g_bufs[i]);

    for (int i = 0; i < 20; i++) { struct timespec_t t={0,100000000}; sys_nanosleep(&t,0); }
    NTLOG_INT("frames=", (int)g_frames);
    NTLOG_INT("bytes=", (int)g_bytes);

    g_state = 0;
    OMX_SendCommand(g_rd, OMX_CommandStateSet, OMX_StateIdle, 0);
    for (int i = 0; i < 100 && !g_state; i++) { struct timespec_t t={0,10000000}; sys_nanosleep(&t,0); }
    for (int i = 0; i < g_n; i++) if (g_bufs[i]) OMX_FreeBuffer(g_rd, out, g_bufs[i]);
    if (g_free) g_free(g_rd);
    g_rd = 0;
    NTLOG("done");
}

int natartos_mod_init(void *(*loader_dlsym)(void *, const char *)) {
    g_dlsym = (dlsym_fn)loader_dlsym;
    pthread_create_fn pc = (pthread_create_fn)g_dlsym(RTLD_DEFAULT, "pthread_create");
    if (!pc) return 1;
    unsigned long tid;
    pc(&tid, 0, (void *(*)(void *))worker, 0);
    return 0;
}
