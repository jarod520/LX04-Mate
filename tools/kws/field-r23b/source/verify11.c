/* local_verify_cnn22.c -- On-device CNN temporal-head verifier (LX04 Approach 22).
 *
 * Frozen live Zipformer encoder (128-dim ONNX) + CNN head (seg22_u22_hn8_s2).
 * ORT is loaded with dlopen at runtime (libonnxruntime.so is already on
 * the device in the kws dir, in LD_LIBRARY_PATH via run.sh).
 *
 * Scoring (must match the PyTorch export exactly; verified round-trip
 * max abs diff 2.43e-06 in export_cnn22.py):
 *   1. fbank (80-dim) -> encoder ONNX -> sequence (T,128).
 *   2. Standardize each frame: z = (x - mean) / std (per-dim).
 *   3. Conv1d(128->64, k=5, pad=2) + ReLU. Weight layout in cnn22_weights.h:
 *      conv_w[((out*128)+in)*5 + k].
 *   4. [Max-pool(64); mean-pool(64)] over valid frames -> 128-dim.
 *      Mean-pool is the coverage/duration signal: max-pool alone cannot
 *      distinguish a 100 ms phrase tail from a full phrase (Approach 21
 *      root cause: the old head scored pure silence 0.99).
 *   5. MLP: Linear(128->64) + ReLU -> Linear(64->1), mlp0_w[out*128+in],
 *      mlp2_w[in]. Sigmoid -> P(wake).
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <math.h>
#include <dlfcn.h>
#include <sys/time.h>

#include "onnxruntime_c_api.h"
#include "fbank.h"
#include "cnn22_weights.h"
#include "local_verify_cnn22.h"
#include "route25.h"

/* ---- ORT handles ---- */
static void *g_cnn_ort_handle = NULL;
static const OrtApi *g_cnn_ort = NULL;
static unsigned g_cnn_ort_api_version = 0;
static const char *g_cnn_ort_version_str = NULL;
static OrtEnv *g_cnn_env = NULL;
static OrtSession *g_cnn_session = NULL;
static OrtMemoryInfo *g_cnn_mem_info = NULL;
int wake13_review=0;
int dispersed21=0;
/* R25 verifier stage timings (ms) + last decision reason, read by gate5.c.
 * Index: 0 fbank, 1 ORT Run, 2 CNN head, 3 temporal10/aux, 4 complete12,
 * 5 whole local_verify_cnn22_score call. */
double verify_stage_ms[6];
int verify_cnn_skipped=0;
/* R25 [diag]: raw scores of the last review; negative = skipped/unavailable.
 * Read-only exports for gate5.c's opt-in HM_DIAG_SCORES line (diag25.h). */
float verify_diag_aux=-1.0f;
float verify_diag_complete=-1.0f;
float verify_diag_cnn=-1.0f;
const char *verify11_reason="";
static char g_verify_reason[96];
static int g_cnn_threads = 3;

static double cnn_now_ms(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (double)tv.tv_sec * 1000.0 + (double)tv.tv_usec / 1000.0;
}

static int cnn_ort_check(OrtStatus *st, const char *what) {
    if (st == NULL) return 0;
    const char *msg = g_cnn_ort->GetErrorMessage(st);
    fprintf(stderr, "[local_verify_cnn22] ORT error in %s: %s\n", what,
            msg ? msg : "(no message)");
    g_cnn_ort->ReleaseStatus(st);
    return -1;
}

int local_verify_cnn22_init(const char *onnx_path, int num_threads) {
    if (g_cnn_session != NULL) return 0; /* already initialized */
    if (num_threads > 0) g_cnn_threads = num_threads;

    g_cnn_ort_handle = dlopen("libonnxruntime.so", RTLD_NOW | RTLD_LOCAL);
    if (!g_cnn_ort_handle) {
        g_cnn_ort_handle = dlopen(
            "/data/adb/lx04-mate/releases/field-followup-a10d6446/kws/libonnxruntime.so",
            RTLD_NOW | RTLD_LOCAL);
    }
    if (!g_cnn_ort_handle) {
        fprintf(stderr, "[local_verify_cnn22] dlopen libonnxruntime.so failed: %s\n",
                dlerror());
        return -1;
    }
    typedef const OrtApiBase *(ORT_API_CALL *POrtGetApiBase)(void);
    POrtGetApiBase pGetApiBase =
        (POrtGetApiBase)dlsym(g_cnn_ort_handle, "OrtGetApiBase");
    if (!pGetApiBase) {
        fprintf(stderr, "[local_verify_cnn22] dlsym OrtGetApiBase failed: %s\n",
                dlerror());
        dlclose(g_cnn_ort_handle);
        g_cnn_ort_handle = NULL;
        return -1;
    }
    const OrtApiBase *base = pGetApiBase();
    if (!base) {
        fprintf(stderr, "[local_verify_cnn22] OrtGetApiBase returned NULL\n");
        dlclose(g_cnn_ort_handle);
        g_cnn_ort_handle = NULL;
        return -1;
    }
    g_cnn_ort_version_str = base->GetVersionString();
    static const unsigned try_versions[] = {ORT_API_VERSION, 21, 20, 17, 16,
                                            15, 14, 13, 12, 11, 10, 7, 5, 3, 1};
    g_cnn_ort = NULL;
    for (size_t i = 0; i < sizeof(try_versions) / sizeof(try_versions[0]); i++) {
        g_cnn_ort = base->GetApi(try_versions[i]);
        if (g_cnn_ort) {
            g_cnn_ort_api_version = try_versions[i];
            break;
        }
    }
    if (!g_cnn_ort) {
        fprintf(stderr, "[local_verify_cnn22] GetApi failed for all versions\n");
        dlclose(g_cnn_ort_handle);
        g_cnn_ort_handle = NULL;
        return -1;
    }
    fprintf(stderr,
            "[local_verify_cnn22] ORT version %s, API version %u (header %u)\n",
            g_cnn_ort_version_str ? g_cnn_ort_version_str : "?",
            g_cnn_ort_api_version, ORT_API_VERSION);

    if (cnn_ort_check(g_cnn_ort->CreateEnv(ORT_LOGGING_LEVEL_WARNING,
                                           "lx04-cnn22", &g_cnn_env),
                      "CreateEnv") != 0) {
        goto fail;
    }
    OrtSessionOptions *so = NULL;
    if (cnn_ort_check(g_cnn_ort->CreateSessionOptions(&so),
                      "CreateSessionOptions") != 0) {
        goto fail;
    }
    if (cnn_ort_check(g_cnn_ort->SetIntraOpNumThreads(so, g_cnn_threads),
                      "SetIntraOpNumThreads") != 0) {
        g_cnn_ort->ReleaseSessionOptions(so);
        goto fail;
    }
    /* Keep cold start under the gateway readiness timeout. */
    if (cnn_ort_check(g_cnn_ort->SetSessionGraphOptimizationLevel(
                          so, ORT_DISABLE_ALL),
                      "SetSessionGraphOptimizationLevel") != 0) {
        g_cnn_ort->ReleaseSessionOptions(so);
        goto fail;
    }
    if (cnn_ort_check(g_cnn_ort->CreateSession(g_cnn_env, onnx_path, so,
                                              &g_cnn_session),
                      "CreateSession") != 0) {
        g_cnn_ort->ReleaseSessionOptions(so);
        goto fail;
    }
    g_cnn_ort->ReleaseSessionOptions(so);
    if (cnn_ort_check(g_cnn_ort->CreateCpuMemoryInfo(OrtArenaAllocator,
                                                    OrtMemTypeDefault,
                                                    &g_cnn_mem_info),
                      "CreateCpuMemoryInfo") != 0) {
        goto fail;
    }
    fprintf(stderr, "[local_verify_cnn22] session loaded: %s (threads=%d)\n",
            onnx_path, g_cnn_threads);
    return 0;

fail:
    local_verify_cnn22_close();
    return -1;
}

void local_verify_cnn22_close(void) {
    if (g_cnn_mem_info) {
        g_cnn_ort->ReleaseMemoryInfo(g_cnn_mem_info);
        g_cnn_mem_info = NULL;
    }
    if (g_cnn_session) {
        g_cnn_ort->ReleaseSession(g_cnn_session);
        g_cnn_session = NULL;
    }
    if (g_cnn_env) {
        g_cnn_ort->ReleaseEnv(g_cnn_env);
        g_cnn_env = NULL;
    }
    /* Do NOT dlclose (see local_verify.c: segfaults on this device). */
    g_cnn_ort_handle = NULL;
    g_cnn_ort = NULL;
    g_cnn_ort_api_version = 0;
    g_cnn_ort_version_str = NULL;
}

const char *local_verify_cnn22_ort_version(void) { return g_cnn_ort_version_str; }
unsigned local_verify_cnn22_ort_api_version(void) { return g_cnn_ort_api_version; }

/* ---- CNN head: standardize -> Conv1d(128->64,k=5,pad=2) + ReLU ->
 *      [max-pool(64); mean-pool(64)] over frames -> Linear(128->64) + ReLU
 *      -> Linear(64->1) -> sigmoid. enc is (T,128) row-major float32,
 *      T valid frames. Returns P in [0,1]. */
static float cnn_head_score(const float *enc, int64_t T) {
    /* Standardize into a scratch buffer (T,128), float. */
    float *z = (float *)malloc(sizeof(float) * (size_t)T * 128);
    if (!z) return -1.0f;
    for (int64_t t = 0; t < T; t++) {
        const float *row = enc + (size_t)t * 128;
        float *zr = z + (size_t)t * 128;
        for (int d = 0; d < 128; d++) {
            zr[d] = (row[d] - cnn22_mean[d]) / cnn22_std[d];
        }
    }
    /* Conv1d + ReLU: out[c][t], c in 0..63, t in 0..T-1.
     * out[c][t] = bias[c] + sum_d sum_k W[c][d][k] * zpad[t+k-2][d],
     * where zpad is z with 2 zero frames on each side. */
    float *conv = (float *)malloc(sizeof(float) * (size_t)T * 64);
    if (!conv) { free(z); return -1.0f; }
    for (int64_t t = 0; t < T; t++) {
        for (int c = 0; c < 64; c++) {
            double acc = (double)cnn22_conv_b[c];
            for (int k = 0; k < 5; k++) {
                int64_t tt = t + k - 2;
                if (tt < 0 || tt >= T) continue; /* zero padding */
                const float *zr = z + (size_t)tt * 128;
                const float *w = &cnn22_conv_w[((size_t)c * 128) * 5 + (size_t)k];
                /* w layout: [c][d][k] -> stride between d is 5 */
                for (int d = 0; d < 128; d++) {
                    acc += (double)zr[d] * (double)w[(size_t)d * 5];
                }
            }
            float v = (float)acc;
            conv[(size_t)t * 64 + c] = (v > 0.0f) ? v : 0.0f; /* ReLU */
        }
    }
    free(z);
    /* [Max-pool(64); mean-pool(64)] over valid frames -> pooled[128].
     * Mean-pool divides by the valid frame count (all T frames are valid
     * here); it is the coverage/duration signal that separates a full
     * phrase (high mean) from a short tail or silence (low mean). */
    double pooled[128];
    for (int c = 0; c < 64; c++) pooled[c] = -1e30;
    for (int c = 0; c < 64; c++) pooled[64 + c] = 0.0;
    for (int64_t t = 0; t < T; t++) {
        const float *row = conv + (size_t)t * 64;
        for (int c = 0; c < 64; c++) {
            if ((double)row[c] > pooled[c]) pooled[c] = (double)row[c];
            pooled[64 + c] += (double)row[c];
        }
    }
    free(conv);
    if (T > 0) {
        for (int c = 0; c < 64; c++) pooled[64 + c] /= (double)T;
    }
    /* MLP: hidden[64] = ReLU(W0 @ pooled + b0); logit = W1 @ hidden + b1.
     * W0 is [64][128]: pooled[0..63] = max-pool, pooled[64..127] = mean-pool. */
    double hidden[64];
    for (int j = 0; j < 64; j++) {
        double acc = (double)cnn22_mlp0_b[j];
        for (int i = 0; i < 128; i++) {
            acc += pooled[i] * (double)cnn22_mlp0_w[(size_t)j * 128 + i];
        }
        hidden[j] = (acc > 0.0) ? acc : 0.0;
    }
    double logit = (double)cnn22_mlp2_b[0];
    for (int j = 0; j < 64; j++) {
        logit += hidden[j] * (double)cnn22_mlp2_w[j];
    }
    /* sigmoid, numerically safe */
    if (logit >= 0.0) {
        double e = exp(-logit);
        return (float)(1.0 / (1.0 + e));
    } else {
        double e = exp(logit);
        return (float)(e / (1.0 + e));
    }
}

float local_verify_cnn22_score(const int16_t *pcm, int n_samples,
                             double *out_ms, int *out_frames) {
    verify_diag_aux=-1.0f;
    verify_diag_complete=-1.0f;
    verify_diag_cnn=-1.0f;
    if (!g_cnn_session || !g_cnn_ort || !pcm || n_samples < FBANK_FRAME_LEN) {
        return -1.0f;
    }
    double t0 = cnn_now_ms();
    int i;
    for(i=0;i<6;i++) verify_stage_ms[i]=0.0;
    verify_cnn_skipped=0;
    g_verify_reason[0]='\0';
    verify11_reason=g_verify_reason;

    /* 1. fbank: (n_frames, 80) float32 */
    int n_frames = fbank_num_frames(n_samples);
    if (n_frames <= 0) return -1.0f;
    float *fbank = (float *)malloc(sizeof(float) * (size_t)n_frames * 80);
    if (!fbank) return -1.0f;
    int got_frames = 0;
    double t_fb0 = cnn_now_ms();
    if (fbank_extract(pcm, n_samples, fbank, &got_frames) != 0 ||
        got_frames <= 0) {
        free(fbank);
        return -1.0f;
    }
    verify_stage_ms[0] = cnn_now_ms() - t_fb0;
    n_frames = got_frames;
    if (out_frames) *out_frames = n_frames;

    /* 2. ORT inputs: x (1, n_frames, 80) float32, x_lens (1,) int64 */
    int64_t x_shape[3] = {1, n_frames, 80};
    int64_t lens_shape[1] = {1};
    int64_t x_lens_val[1] = {n_frames};
    OrtValue *x_val = NULL;
    OrtValue *lens_val = NULL;
    OrtValue *out_val = NULL;
    OrtValue *out_lens_val = NULL;
    float prob = -1.0f;

    if (cnn_ort_check(g_cnn_ort->CreateTensorWithDataAsOrtValue(
                          g_cnn_mem_info, fbank,
                          sizeof(float) * (size_t)n_frames * 80,
                          x_shape, 3, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,
                          &x_val),
                      "CreateTensor x") != 0) {
        goto done;
    }
    if (cnn_ort_check(g_cnn_ort->CreateTensorWithDataAsOrtValue(
                          g_cnn_mem_info, x_lens_val, sizeof(int64_t),
                          lens_shape, 1, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64,
                          &lens_val),
                      "CreateTensor x_lens") != 0) {
        goto done;
    }
    const char *input_names[2] = {"x", "x_lens"};
    const OrtValue *inputs[2] = {x_val, lens_val};
    const char *output_names[2] = {"encoder_out", "encoder_out_lens"};
    OrtValue *outputs[2] = {NULL, NULL};
    double t_ort0 = cnn_now_ms();
    if (cnn_ort_check(g_cnn_ort->Run(g_cnn_session, NULL, input_names, inputs, 2,
                                     output_names, 2, outputs),
                      "Run") != 0) {
        goto done;
    }
    verify_stage_ms[1] = cnn_now_ms() - t_ort0;
    out_val = outputs[0];
    out_lens_val = outputs[1];
    if (!out_val || !out_lens_val) goto done;

    /* 3. encoder_out (1, T_enc, 128) float32; valid frames = lens[0] */
    float *enc = NULL;
    int64_t *enc_lens = NULL;
    if (cnn_ort_check(g_cnn_ort->GetTensorMutableData(out_val, (void **)&enc),
                      "GetTensorMutableData encoder_out") != 0) {
        goto done;
    }
    if (cnn_ort_check(g_cnn_ort->GetTensorMutableData(out_lens_val,
                                                     (void **)&enc_lens),
                      "GetTensorMutableData encoder_out_lens") != 0) {
        goto done;
    }
    if (!enc || !enc_lens) goto done;
    int64_t t_enc = enc_lens[0];
    if (t_enc <= 0) goto done;

    /* 4. R25: route-aware temporal heads + CNN head (route25.h).
     * The decision formulas are unchanged from R24b; the CNN head and the
     * completeness model are only run when the active route still needs
     * them (lazy evaluation, pure latency saving; verify_cnn_skipped logs it).
     * See docs/R25-dual-anchor-and-latency.md and test_gate.py. */
    extern float temporal10(const float*,int);
    extern int allow10(float,float);
    extern float complete12(const float*,int);
    int r = wake13_review;
    float cnn = 0.0f;
    float complete = -1.0f;
    double t_aux0 = cnn_now_ms();
    float aux = temporal10(enc, (int)t_enc);
    verify_diag_aux = aux;
    verify_stage_ms[3] = cnn_now_ms() - t_aux0;
    if (aux < 0.0f) {
        fprintf(stderr, "[C11] cnn=skip aux=%.9g route=%d\n", aux, r);
        prob = -1.0f;
        snprintf(g_verify_reason, sizeof g_verify_reason, "aux_neg");
    } else if (r == 4 || r == 5) {
        float r4_min_cnn = route25_route4_min_cnn_eff();
        double tc0 = cnn_now_ms();
        complete = complete12(enc, (int)t_enc);
        verify_diag_complete = complete;
        verify_stage_ms[4] = cnn_now_ms() - tc0;
        fprintf(stderr, "[C19] complete=%.6f aux=%.6f\n", complete, aux);
        if ((r == 5 || (r == 4 && r4_min_cnn > 0.0f)) &&
            complete >= 0.0f && aux >= 0.90f && complete >= 0.50f) {
            double tc = cnn_now_ms();
            cnn = cnn_head_score(enc, t_enc);
            verify_diag_cnn = cnn;
            verify_stage_ms[2] = cnn_now_ms() - tc;
            fprintf(stderr, "[C11] cnn=%.9g aux=%.9g\n", cnn, aux);
        } else {
            verify_cnn_skipped = 1;
            fprintf(stderr, "[C11] cnn=skip aux=%.9g route=%d\n", aux, r);
        }
        prob = (cnn < 0.0f) ? -1.0f : route25_route45_guarded(r, cnn, aux, complete, r4_min_cnn);
        route25_route45_guarded_reason(r, cnn, aux, complete, r4_min_cnn,
                                       g_verify_reason, sizeof g_verify_reason);
    } else if (r == 3 || r == 7) {
        /* Background is not permission to bypass phrase verification.
         * R24b: route 7 (background + cross24) adds a rescue path that
         * accepts aux >= 0.90 AND completeness >= 0.90; the R23b route-3
         * conditions stay in force so the promotion is additive.
         * R25.1: optional ROUTE37_MIN_CNN / ROUTE_GUARD_STRICT forces cnn
         * verification even when c1/c3 would otherwise skip it. */
        float r37_min_cnn = route25_route3_min_cnn_eff();
        double tc0 = cnn_now_ms();
        complete = complete12(enc, (int)t_enc);
        verify_diag_complete = complete;
        verify_stage_ms[4] = cnn_now_ms() - tc0;
        fprintf(stderr, "[C23] background complete=%.8g%s\n", complete,
                r == 7 ? " r24b" : "");
        int c1 = (complete >= 0.0f && aux >= .98f && complete >= .30f);
        int c3 = (complete >= 0.0f && r == 7 && aux >= .90f && complete >= .90f);
        if (r37_min_cnn <= 0.0f && complete >= 0.0f && c1) {
            /* clause 1 already passes: cnn cannot change the result */
            verify_cnn_skipped = 1;
            fprintf(stderr, "[C11] cnn=skip aux=%.9g route=%d\n", aux, r);
        } else if (r37_min_cnn <= 0.0f && complete >= 0.0f && c3) {
            verify_cnn_skipped = 1;
            fprintf(stderr, "[C11] cnn=skip aux=%.9g route=%d\n", aux, r);
        } else if (complete >= 0.0f) {
            double tc = cnn_now_ms();
            cnn = cnn_head_score(enc, t_enc);
            verify_diag_cnn = cnn;
            verify_stage_ms[2] = cnn_now_ms() - tc;
            fprintf(stderr, "[C11] cnn=%.9g aux=%.9g\n", cnn, aux);
        } else {
            verify_cnn_skipped = 1;
            fprintf(stderr, "[C11] cnn=skip aux=%.9g route=%d\n", aux, r);
        }
        prob = (cnn < 0.0f) ? -1.0f : route25_route3_guarded(cnn, aux, complete, r == 7, r37_min_cnn);
        if (prob == 0.0f && r37_min_cnn > 0.0f && cnn < r37_min_cnn && (c1 || c3)) {
            snprintf(g_verify_reason, sizeof g_verify_reason, "rej|r37_cnn");
        } else {
            route25_route3_reason(cnn, aux, complete, r == 7,
                                  g_verify_reason, sizeof g_verify_reason);
        }
        fprintf(stderr, "[C25] route3 r7=%d prob=%.9g reason=%s\n",
                r == 7, prob, g_verify_reason);
    } else if (r == 2) {
        /* Consensus route: completeness is still computed for its -1 error
         * sentinel. R25 adds the env-gated route2 guard (route25.h): with the
         * default env (ROUTE2_MIN_AUX=0 / ROUTE2_MIN_COMPLETE=0) the decision
         * stays accept for complete >= 0 (pinned by test_gate.py r24b.34).
         * 08:46:56 TV false wake was route=2 aux=0.0017 complete=0.044. */
        double tc0 = cnn_now_ms();
        complete = complete12(enc, (int)t_enc);
        verify_diag_complete = complete;
        verify_stage_ms[4] = cnn_now_ms() - tc0;
        fprintf(stderr, "[C12] complete=%.8g cutoff=route2\n", complete);
        verify_cnn_skipped = 1;
        fprintf(stderr, "[C11] cnn=skip aux=%.9g route=%d\n", aux, r);
        {
            Route25Route2Guard r2cfg;
            route25_route2_config(&r2cfg);
            prob = route25_route2_guard(aux, complete, r2cfg.min_aux,
                                        r2cfg.min_complete);
            route25_route2_reason(aux, complete, r2cfg.min_aux,
                                  r2cfg.min_complete,
                                  g_verify_reason, sizeof g_verify_reason);
            fprintf(stderr,
                    "[C25] route2 aux=%.9g complete=%.9g min_aux=%.9g "
                    "min_comp=%.9g prob=%.9g reason=%s\n",
                    aux, complete, r2cfg.min_aux, r2cfg.min_complete, prob,
                    g_verify_reason);
        }
    } else {
        float r1_min_cnn = route25_route1_min_cnn_eff();
        float r0_weak_aux = route25_route0_weak_aux();
        float r0_weak_comp = route25_route0_weak_min_complete();
        double tc = cnn_now_ms();
        cnn = cnn_head_score(enc, t_enc);
        verify_diag_cnn = cnn;
        verify_stage_ms[2] = cnn_now_ms() - tc;
        fprintf(stderr, "[C11] cnn=%.9g aux=%.9g\n", cnn, aux);
        if (cnn < 0.0f) {
            prob = -1.0f;
            snprintf(g_verify_reason, sizeof g_verify_reason, "cnn_neg");
        } else if (r == 1 && r1_min_cnn > 0.0f && cnn < r1_min_cnn) {
            fprintf(stderr, "[C25] route1 cnn floor reject cnn=%.9g min=%.9g\n",
                    cnn, r1_min_cnn);
            prob = 0.0f;
            snprintf(g_verify_reason, sizeof g_verify_reason, "rej|r1_cnn");
        } else if (r != 2 && ((cnn < .0001f && aux < (r ? .85f : r0_weak_aux)) || (r && aux < .50f))) {
            fprintf(stderr, "[C23] weak agreement reject\n");
            prob = 0.0f;
            snprintf(g_verify_reason, sizeof g_verify_reason, "weak_agree");
        } else if (!allow10(cnn, aux) && !(cnn >= 1e-8f && aux >= 0.995f) &&
                   !(r && aux > .9f) &&
                   !(r == 0 && r0_weak_aux < .98f && aux >= r0_weak_aux) &&
                   r != 2) {
            prob = 0.0f;
            snprintf(g_verify_reason, sizeof g_verify_reason, "allow10");
        } else {
            double tc0 = cnn_now_ms();
            complete = complete12(enc, (int)t_enc);
            verify_diag_complete = complete;
            verify_stage_ms[4] = cnn_now_ms() - tc0;
            /* R24b: a long word gap (dispersed21 = max_gap_ms >= 500) raises
             * the main-path completeness cutoff from 0.30 to 0.85. */
            float cutoff = allow10(cnn, aux) ? (dispersed21 ? 0.85f : 0.05f) : 0.50f;
            if (r == 0 && cnn < .0001f && r0_weak_comp > cutoff) cutoff = r0_weak_comp;
            fprintf(stderr, "[C12] complete=%.8g cutoff=%.2f\n", complete, cutoff);
            prob = complete < 0 ? -1.0f : (float)(complete >= cutoff || r == 2);
            snprintf(g_verify_reason, sizeof g_verify_reason, "%s",
                     complete < 0 ? "complete_neg" :
                     (complete >= cutoff ? "accept" : "complete_cutoff"));
        }
    }
    verify_stage_ms[5] = cnn_now_ms() - t0;

done:
    if (out_val) g_cnn_ort->ReleaseValue(out_val);
    if (out_lens_val) g_cnn_ort->ReleaseValue(out_lens_val);
    if (lens_val) g_cnn_ort->ReleaseValue(lens_val);
    if (x_val) g_cnn_ort->ReleaseValue(x_val);
    free(fbank);
    if (out_ms) *out_ms = cnn_now_ms() - t0;
    return prob;
}
