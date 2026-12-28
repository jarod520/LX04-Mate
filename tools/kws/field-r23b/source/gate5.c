/* kws-gate-tm-local22.c — Two-mode hm-kws wrapper with LOCAL CNN verifier gating
 * (LX04 Approach 22, direction (c)), plus Approach 27 run6 ON-DEMAND.
 *
 * Approach 27 (2026-12-11): the run6 detector no longer receives audio
 * continuously. The gate tracks the incoming audio level (fast-attack,
 * slow-release) and only feeds run6 when the room is loud (TV/noise);
 * in a quiet room run6 gets no audio, blocks on stdin, and burns ~0 CPU,
 * while the live detector keeps running. This frees ~0.85 core for the
 * native XiaoAi stack (MiVpmService), which was starved by the two
 * detectors running flat-out (lag investigation: load avg 9-10 on 4 cores).
 * Set RUN6_ONDEMAND=0 to restore the Approach 22 always-feed behaviour.
 *
 * Level tracker (audio pump thread, per 4096-byte / 128 ms chunk):
 *   level = max(chunk_rms, level * RUN6_DECAY)   // fast attack, slow release
 *   RUN6_DECAY 0.995/chunk -> half-life ~18 s, so run6 stays on ~20-50 s
 *   after TV stops (hold), and a single loud chunk turns it on at once.
 *   ON : level >= RUN6_ON_RMS  (default 0.005, same as RMS_FLOOR: a segment
 *        below this is never verified, so run6 need not see it)
 *   OFF: level <  RUN6_OFF_RMS (default 0.002, hysteresis)
 * The ring buffer is ALWAYS appended (live detector events need it for
 * verification segments); only the run6 stdin feed is gated. The run6
 * process stays alive with its model loaded, so resume has no startup
 * latency; its decoder state is stale after a gap, but the live detector
 * covers the transition and TV is normally on for a while before a wake.
 * Transitions are logged as [kws-gate-tm-local22] run6 ON/OFF (level=...).
 *
 * Approach 27b (2026-12-11, same day): run6's fed_samples counts only the
 * audio IT received, so after a starved (OFF) period it lags the absolute
 * ring position by the missed samples. The gate adds that offset back
 * (g_run6_written_samples) before extracting the verification segment;
 * without it the gate extracts silence and wrongly RMS-FLOOR-rejects real
 * run6 hits (TV recall regression). Found by the targeted on-demand test:
 * 9 run6 HITs on loud TV audio were all extracted as silence (rms=0.0000).
 *
 * Same structure as kws-gate-tm-local.c (Approach 19), but the MODE SWITCH IS
 * GONE for candidate selection (UNION routing). Approach 20 proved the RMS
 * 0.085 switch misroutes 8/40 snr6 TV targets (segment RMS 0.058-0.081 <
 * 0.085) to quiet mode, where the live detector misses them entirely — they
 * never even get a candidate, so no threshold can recover them. The CNN
 * scores of those 8 fixtures at held-out offsets are >=0.9 for 21/27 offsets
 * (Approach 20 holdout), so the verifier CAN accept them if it ever sees them.
 *
 * UNION routing (Approach 22, same as Approach 21):
 * - Live detector events: require l2_passed==true, CNN threshold
 *   VERIFIER_THRESHOLD_QUIET (0.3) — regardless of segment RMS.
 * - Run6 detector events: L1 (any l2_passed), CNN threshold
 *   VERIFIER_THRESHOLD_TV (0.9) — regardless of segment RMS.
 * - RMS is still computed and logged (diagnostics), but no longer gates
 *   which detector's candidates are verified.
 * - DEDUP: a wake event forwarded within DEDUP_MS (default 1000) of the
 *   previously forwarded wake's fed_samples is suppressed as a duplicate
 *   (both detectors now fire on the same fixture). Distinct fixtures are
 *   >= ~4 s apart (2 s gap + fixture duration), so 1000 ms is safe.
 *   Shortened from 2000 (Approach 21) because the old window let a
 *   silence-segment accept DUP-suppress the real in-window trigger
 *   (2 quiet targets lost in Approach 21).
 * - RMS FLOOR (Approach 22, new): a segment with RMS < RMS_FLOOR (default
 *   0.005) is rejected WITHOUT scoring and WITHOUT setting last_forward.
 *   The union-aware head was trained on 50 pure-silence negatives and
 *   scores silence ~0.0, so this is a belt-and-braces guard: a silence
 *   accept must never DUP-suppress the real trigger that follows.
 *   Verified safe: no genuine in-window target trigger has RMS < 0.005
 *   except the 7 silence artifacts, whose windows have real triggers later.
 *
 * What changed vs Approach 21 (the head, not the routing):
 * - New CNN temporal head (seg22_u22_hn8_s2), retrained on the 547 actual
 *   deployed candidate segments Approach 21 verified (401 verified + 146
 *   DUP), plus jittered copies, 50 pure-silence negatives, and hard
 *   negatives (accepted false triggers) x8. The head adds a MEAN-pool
 *   branch next to max-pool — the coverage/duration signal that lets it
 *   reject phrase tails and silence, which the Approach 19 head accepted
 *   at 0.99 (the Approach 21 distribution-shift root cause).
 * - Offline: Val-A quiet 40/40, homo 0/40, TV 30/40, homo_tv 0/40,
 *   pure_tv 0/8, cmd 0/60 (live 0.3 / run6 0.9).
 *
 * Thresholds UNCHANGED from the live Approach 19 gate (0.3 / 0.9).
 *
 * If the local CNN verifier errors, the gate FAILS OPEN (forwards the event),
 * so the live wake path keeps working.
 *
 * Audio is 16 kHz mono 16-bit PCM (32000 bytes/s). The ring buffer holds
 * the last 8 s. The verifier segment is the last 2.5 s (40000 samples)
 * ending at fed_samples.
 *
 * Run6 model files: expected in model-run6/ (same filenames as live model
 * in model/). If model-run6/ is missing or run6 fails to start, the gate
 * falls back to live-detector-only mode and logs a warning.
 * Set RUN6_OFF=1 to force live-only mode.
 *
 * Env:
 *   LOCAL_ONNX_PATH (default <kws-dir>/encoder_nonstream_int8.onnx)
 *   VERIFIER_SEG_MS (default 2500)
 *   VERIFIER_OFF (default 0) — if 1, forward everything (no gating).
 *   RMS_THRESHOLD (default 0.085) — now LOG-ONLY (mode label in logs).
 *   VERIFIER_THRESHOLD_QUIET (default 0.3)
 *   VERIFIER_THRESHOLD_TV (default 0.9)
 *   RUN6_OFF (default 0) — if 1, do not start the run6 detector.
 *   RUN6_MODEL_DIR (default "model-run6")
 *   DEDUP_MS (default 1000) — suppress a forwarded wake within this many
 *     ms (by fed_samples) of the previously forwarded wake.
 *   RMS_FLOOR (default 0.005) — reject a near-silent segment without
 *     scoring and without setting last_forward (Approach 22).
 *   RUN6_ONDEMAND (default 1) — Approach 27: if 1, feed run6 only when the
 *     room is loud (see level tracker above); if 0, always feed run6
 *     (Approach 22 behaviour).
 *   RUN6_ON_RMS (default 0.005) — level at/above which run6 turns on.
 *   RUN6_OFF_RMS (default 0.002) — level below which run6 turns off.
 *
 * Build (NDK r27, ARMv7, dynamic, like verifierd):
 *   $NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi21-clang \
 *     -O2 -o kws-gate-tm-local22 kws-gate-tm-local22.c local_verify_cnn22.c fbank.c \
 *     -lm -ldl -pthread
 */

#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdarg.h>
#include <unistd.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <math.h>
#include <pthread.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <sys/stat.h>
#include <poll.h>
#include <time.h>
#include <sys/time.h>

#include "local_verify_cnn22.h"
#include "gate25.h"
#include "route25.h"
#include "diag25.h"
#include "pcmtee.h"
/* R24b prep: cross24 rescue route 7 (verify11.c) and [lat] stage latency logs.
 * The forwarded JSON line and its shared lag_ms field are never modified.
 * R25: dual-anchor review helpers (gate25.h) and verifier stage timings. */

/* R25 verifier telemetry, written by verify11.c on every review. */
extern double verify_stage_ms[6]; /* fbank, ort run, cnn head, aux, complete, total */
extern int verify_cnn_skipped;
extern const char *verify11_reason;
extern float verify_diag_aux;      /* [diag] raw scores, <0 = skipped/unavailable */
extern float verify_diag_complete;
extern float verify_diag_cnn;

/* ---- config (env-overridable) ---- */
static const char *g_onnx_path =
    "/data/adb/lx04-mate/releases/field-followup-a10d6446/kws/encoder_nonstream_int8.onnx";
static int g_seg_ms = 2500;
static int g_verifier_off = 0;
static double g_rms_threshold = 0.085;
static double g_threshold_quiet = 0.3;
static double g_threshold_tv = 0.9;
static int g_run6_off = 0;
static const char *g_run6_model_dir = "model-run6";
static long g_dedup_ms = 1000;          /* Approach 22: duplicate-wake suppression window (was 2000) */
static double g_rms_floor = 0.005;      /* Approach 22: near-silent segments rejected w/o scoring */
static long long g_last_forward_fed = -1;    /* fed_samples of last forwarded wake event */

/* Approach 27 run6 on-demand: feed run6 only when the room is loud. */
static int g_run6_ondemand = 1;         /* 1 = gate run6 feed by level; 0 = always feed (Approach 22) */
static double g_run6_on_rms = 0.005;    /* level >= this -> run6 ON */
static double g_run6_off_rms = 0.002;   /* level <  this -> run6 OFF */
#define RUN6_DECAY 0.995                /* per 128 ms chunk; half-life ~18 s (hold after TV stops) */
static double g_run6_level = 0.0;       /* fast-attack, slow-release audio level (pump thread only) */
static int g_run6_fed = 1;              /* 1 = run6 currently receiving audio; 0 = starved (idle) */
/* Approach 27b: run6 fed_samples desync fix. run6's fed_samples counts only
 * the audio IT received, so after a starved (OFF) period it lags the gate's
 * absolute ring position by exactly the samples run6 missed. The gate must
 * add that offset back before extracting the verification segment, or it
 * extracts silence and wrongly RMS-FLOOR-rejects real run6 hits (TV recall
 * regression). g_run6_written_samples = total samples the gate wrote to
 * run6's stdin (pump thread only; read under g_ring_mu). Offset at event
 * time = (g_write_pos/2) - g_run6_written_samples. */
static uint64_t g_run6_written_samples = 0;

/* ---- ring buffer: last 8 s of audio ---- */
#define RING_SECONDS 8
#define SAMPLE_RATE 16000
#define BYTES_PER_SAMPLE 2
#define RING_BYTES (RING_SECONDS * SAMPLE_RATE * BYTES_PER_SAMPLE)
static uint8_t g_ring[RING_BYTES];
static uint64_t g_write_pos = 0;
static pthread_mutex_t g_ring_mu = PTHREAD_MUTEX_INITIALIZER;

static int g_live_stdin_fd = -1;   /* write end: to live hm-kws stdin */
static int g_run6_stdin_fd = -1;   /* write end: to run6 hm-kws stdin */
static volatile int g_done = 0;
/* R25 GATEWAY_PCM_TEE: optional read-only non-blocking copy of the PCM that
 * audio_pump reads from the gateway and forwards to hm-kws.real. Default off
 * (zero-initialised enabled=0, pcmtee_push returns immediately). */
static PcmTee g_pcm_tee;

/* UTF-8 for "你好小智" */
static const char KW_WAKE_UTF8[] = "\xe4\xbd\xa0\xe5\xa5\xbd\xe5\xb0\x8f\xe6\x99\xba";

/* ---- helpers ---- */
static void log_msg(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fflush(stderr);
}

static size_t ring_extract(uint64_t start_byte, uint64_t end_byte, uint8_t *out) {
    pthread_mutex_lock(&g_ring_mu);
    uint64_t avail_start = (g_write_pos > RING_BYTES) ? (g_write_pos - RING_BYTES) : 0;
    if (start_byte < avail_start) start_byte = avail_start;
    if (end_byte > g_write_pos) end_byte = g_write_pos;
    size_t n = 0;
    if (end_byte > start_byte) {
        n = (size_t)(end_byte - start_byte);
        for (size_t i = 0; i < n; i++) {
            out[i] = g_ring[(start_byte + i) % RING_BYTES];
        }
    }
    pthread_mutex_unlock(&g_ring_mu);
    return n;
}

/* Compute RMS (0..1) of a 16-bit PCM buffer. */
static double pcm_rms(const uint8_t *pcm, size_t len) {
    if (len < 2) return 0.0;
    size_t n = len / 2;
    double sum = 0.0;
    for (size_t i = 0; i < n; i++) {
        int16_t s = (int16_t)((uint16_t)pcm[2*i] | ((uint16_t)pcm[2*i+1] << 8));
        double v = (double)s / 32768.0;
        sum += v * v;
    }
    return sqrt(sum / (double)n);
}

/* R25: extract one verification segment ending at fed_samples (+ up to 160 ms
 * of already-buffered context) and apply the common linear gain for weak
 * candidates. Returns the number of bytes in seg (always seg_bytes after the
 * zero-pad prefix). `out_rms` is the pre-gain raw RMS, matching the existing
 * primary path's log labels. Used for the second (tail) anchor; the primary
 * anchor keeps the original inline extraction above.
 * NOTE: defined before `seg_bytes` exists in main; takes it as a parameter. */
static size_t gate25_extract_segment(long long fed_samples, int is_run6, int alt_on,
                                     uint8_t *seg, size_t seg_bytes,
                                     double *out_rms) {
    uint64_t end_byte = (uint64_t)fed_samples * BYTES_PER_SAMPLE;
    uint64_t now_byte;
    uint64_t start_byte;
    size_t got;
    double rms;
    pthread_mutex_lock(&g_ring_mu);
    now_byte = g_write_pos;
    pthread_mutex_unlock(&g_ring_mu);
    if (!(alt_on && is_run6) && now_byte > end_byte) {
        uint64_t extra = now_byte - end_byte;
        end_byte += extra < 5120 ? extra : 5120;
    }
    start_byte = (end_byte > seg_bytes) ? (end_byte - seg_bytes) : 0;
    got = ring_extract(start_byte, end_byte, seg);
    if (got < seg_bytes) {
        memmove(seg + (seg_bytes - got), seg, got);
        memset(seg, 0, seg_bytes - got);
        got = seg_bytes;
    }
    rms = pcm_rms(seg, got);
    if (out_rms) *out_rms = rms;
    if (rms > 0 && rms < 0.025) {
        int16_t *x = (int16_t *)seg;
        int peak = 1;
        for (size_t j = 0; j < got / 2; j++) if (abs(x[j]) > peak) peak = abs(x[j]);
        double gain = fmin(10., fmin(0.025 / rms, 28000. / peak));
        if (gain > 1.) for (size_t j = 0; j < got / 2; j++) x[j] = (int16_t)(x[j] * gain);
    }
    return got;
}

static int ring_append_and_forward(const uint8_t *buf, size_t n) {
    pthread_mutex_lock(&g_ring_mu);
    for (size_t i = 0; i < n; i++) {
        g_ring[g_write_pos % RING_BYTES] = buf[i];
        g_write_pos++;
    }
    pthread_mutex_unlock(&g_ring_mu);
    /* Approach 27: track the incoming audio level and gate the run6 feed.
     * Fast attack (a loud chunk raises the level at once) + slow release
     * (decay per chunk) so run6 turns on the moment TV/noise starts and
     * stays on ~20-50 s after it stops. The ring buffer is always appended;
     * only the run6 stdin feed is gated. Runs in the pump thread only. */
    if (g_run6_ondemand && g_run6_stdin_fd >= 0) {
        double chunk_rms = pcm_rms(buf, n);
        if (chunk_rms > g_run6_level) {
            g_run6_level = chunk_rms;
        } else {
            g_run6_level *= RUN6_DECAY;
        }
        if (!g_run6_fed && g_run6_level >= g_run6_on_rms) {
            g_run6_fed = 1;
            log_msg("[kws-gate-tm-local22] run6 ON (level=%.4f >= %.4f)\n",
                    g_run6_level, g_run6_on_rms);
        } else if (g_run6_fed && g_run6_level < g_run6_off_rms) {
            g_run6_fed = 0;
            log_msg("[kws-gate-tm-local22] run6 OFF (level=%.4f < %.4f)\n",
                    g_run6_level, g_run6_off_rms);
        }
    }
    /* forward to live hm-kws stdin */
    size_t off = 0;
    while (off < n) {
        ssize_t w = write(g_live_stdin_fd, buf + off, n - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) return -1;
        off += (size_t)w;
    }
    /* forward to run6 hm-kws stdin (if running AND fed; Approach 27: when
     * starved, run6 blocks on stdin and burns ~0 CPU — the process stays
     * alive with its model loaded, so resume has no startup latency).
     * Approach 27b: count the samples written so the event handler can
     * re-sync run6's fed_samples to the absolute ring position. */
    if (g_run6_stdin_fd >= 0 && (!g_run6_ondemand || g_run6_fed)) {
        off = 0;
        while (off < n) {
            ssize_t w = write(g_run6_stdin_fd, buf + off, n - off);
            if (w < 0) {
                if (errno == EINTR) continue;
                /* run6 write failed; mark it dead but keep going */
                close(g_run6_stdin_fd);
                g_run6_stdin_fd = -1;
                break;
            }
            if (w == 0) break;
            off += (size_t)w;
        }
        if (off > 0) {
            pthread_mutex_lock(&g_ring_mu);
            g_run6_written_samples += (uint64_t)(off / BYTES_PER_SAMPLE);
            pthread_mutex_unlock(&g_ring_mu);
        }
    }
    /* GATEWAY_PCM_TEE (default off): copy the exact bytes just forwarded to
     * hm-kws. Non-blocking push into the tee's ring; buf is never modified. */
    pcmtee_push(&g_pcm_tee, buf, n);
    return 0;
}

/* ---- local CNN verifier ----
 * Run the on-device CNN temporal head on raw PCM.
 * Returns the score (>=0), or -1 on error (fail-open).
 * The caller applies the mode threshold.
 */
static double verifier_score(const uint8_t *pcm, size_t pcm_len) {
    if (g_verifier_off) return 1.0;
    if (pcm_len < 800 || (pcm_len % 2) != 0) return -1.0;
    int n_samples = (int)(pcm_len / 2);
    double ms = 0.0;
    int frames = 0;
    float p = local_verify_cnn22_score((const int16_t *)pcm, n_samples, &ms, &frames);
    if (p < 0.0f) return -1.0;
    log_msg("[kws-gate-tm-local22] cnn score=%.4f frames=%d ms=%.1f\n",
            (double)p, frames, ms);
    return (double)p;
}

/* ---- event parsing ---- */
/* Primary KWS emits nonnegative integer timing fields. Missing or
 * malformed values do not qualify as a fragmented wake. */
static long timing21(const char *s,const char *key){
    const char *p=strstr(s,key);
    if(!p)return -1;
    p+=strlen(key);
    p+=strspn(p," \t");
    if(*p++!=':')return -1;
    p+=strspn(p," \t");
    if(*p<'0'||*p>'9')return -1;
    char *end;
    long x=strtol(p,&end,10);
    end+=strspn(end," \t");
    return (*end==','||*end=='}') && x<=60000 ? x : -1;
}
static int fragmented21(const char *s,long window_ms){
    return timing21(s,"\"wake_dur_ms\"")>window_ms &&
           timing21(s,"\"max_gap_ms\"")>=1000;
}

/* R24b route selection, kept pure so test_gate.py can exercise it. */
static int kws_route_for(int extra,int consensus,int overlap,int wake19,int strong19){
    int route=extra ? (consensus ? 2:(overlap ? 3:1)):0;
    if(extra && wake19)route=strong19 ? 4 : 5;
    return route;
}
/* R24b: background channel (route 3) with cross24 promotes to review=7. */
static int kws_route_r24b(int route,int cross24){
    return (route==3 && cross24) ? 7 : route;
}
static int kws_cross24(const char *line){
    return strstr(line,"\"cross24\":1")!=NULL;
}

typedef struct {
    int is_wake;        /* keyword == 你好小智 */
    int l2_passed;      /* l2_passed == true (0 if field missing/false) */
    long long fed_samples;   /* fed_samples value, -1 if missing */
} WakeEvent;

/* Parse a JSON event line. Returns 1 if keyword==你好小智, else 0. */
static int parse_event(const char *line, WakeEvent *ev) {
    memset(ev, 0, sizeof(*ev));
    ev->fed_samples = -1;
    if (!strstr(line, "\"event\"")) return 0;
    if (!strstr(line, "keyword")) return 0;
    if (!strstr(line, KW_WAKE_UTF8)) return 0;
    ev->is_wake = 1;
    const char *lp = strstr(line, "\"l2_passed\"");
    if (lp) {
        lp += 11;
        while (*lp && (*lp == ' ' || *lp == '\t' || *lp == ':')) lp++;
        if (strncmp(lp, "true", 4) == 0) ev->l2_passed = 1;
    }
    const char *fs = strstr(line, "\"fed_samples\"");
    if (fs) {
        fs += 13;
        while (*fs && (*fs == ' ' || *fs == '\t' || *fs == ':')) fs++;
        char *end = NULL;
        long long v = strtoll(fs, &end, 10);
        if (end != fs && v >= 0) ev->fed_samples = v;
    }
    return 1;
}

/* ---- R24 prep: stage-by-stage latency logs (stderr only) ----
 * R23b-plan section 3 asks for keyword end, candidate, review start/end,
 * gateway submit, core accept and first audio out as separate stages, and
 * warns NOT to write the whole latency into the shared lag_ms field: Core
 * uses lag_ms for the wake-ack deadline (1_500 - lag_ms) and for
 * wake_end_cursor. These helpers only read clocks and log [lat] lines.
 * All components on LX04 use the same epoch clock (SystemTime in gateway and
 * Core), so wall_ms fields join directly with gateway/Core logs. */
static uint64_t lat_mono_ms(void){
    struct timespec ts;
    if(clock_gettime(CLOCK_MONOTONIC,&ts)!=0)return 0;
    return (uint64_t)ts.tv_sec*1000u+(uint64_t)ts.tv_nsec/1000000u;
}
static uint64_t lat_wall_ms(void){
    struct timeval tv;
    gettimeofday(&tv,NULL);
    return (uint64_t)tv.tv_sec*1000u+(uint64_t)tv.tv_usec/1000u;
}
/* Recent reviewed anchors (samples) flag the same utterance queued for review
 * twice (R23b-plan section 3: "same sentence reviewed twice" ratio). */
#define LAT_RECENT 8
#define LAT_REPEAT_WINDOW_SAMPLES (SAMPLE_RATE*800/1000)
static long long g_lat_recent_fed[LAT_RECENT];
static int g_lat_recent_n=0,g_lat_recent_pos=0;
static unsigned long g_lat_reviews=0,g_lat_repeat=0,g_lat_accept=0;
static int lat_same_utterance(long long fed){
    for(int i=0;i<g_lat_recent_n;i++){
        long long d=g_lat_recent_fed[i]-fed;
        if(d<0)d=-d;
        if(d<=LAT_REPEAT_WINDOW_SAMPLES)return 1;
    }
    return 0;
}
static void lat_note_review(long long fed,int repeat){
    g_lat_reviews++;
    if(repeat)g_lat_repeat++;
    g_lat_recent_fed[g_lat_recent_pos]=fed;
    g_lat_recent_pos=(g_lat_recent_pos+1)%LAT_RECENT;
    if(g_lat_recent_n<LAT_RECENT)g_lat_recent_n++;
}

/* ---- R25 env knobs (parsed in main before threads start) ---- */
static int g_wake13_weak = 1;    /* WAKE13_WEAK: weak/spike wake13 ticket */
static int g_dual_anchor = 1;    /* DUAL_ANCHOR: tail-anchor second review */
static int g_verify_threads = 2; /* VERIFIER_THREADS: ORT intra-op threads */

/* ---- R25 [diag] read-only diagnostic scores: start ---- */
/* Opt-in HM_DIAG_SCORES=1: one single-line [diag] record after each gate
 * decision (docs/R25-diag-scores.md). Read once at startup; when off
 * (default) no [diag] line is emitted and the hot path only tests g_diag_on.
 * Strictly read-only: no decision, threshold, route or timing is touched. */
static int g_diag_on = 0;
static Diag25 g_diag;

static void gate_diag_init(void) {
    g_diag_on = diag25_env_enabled(getenv("HM_DIAG_SCORES"));
    diag25_init(&g_diag);
}

/* Called after a decision has been made (never before). aux/complete/cnn are
 * the raw scores of the decision pass read from verify11.c; negative means
 * skipped/unavailable and prints as null. Fields the gate does not track at
 * decision time (peak_* offsets, tick_mask, tick_missing, window_complete)
 * stay null -- nothing is fabricated and nothing blocks waiting for tail
 * frames. guard2 thresholds are the active route25_route2_config values. */
static void gate_diag_note_decision(int route, int cross24,
                                    int accepted, int final_err,
                                    const char *reason, int review_ms) {
    if (!g_diag_on) return;
    uint64_t mono = lat_mono_ms();
    if (!diag25_allow(&g_diag, mono)) return;
    Diag25Record r;
    Route25Route2Guard g2;
    char line[512];
    diag25_record_init(&r);
    r.wall_ms = lat_wall_ms();
    r.mono_ms = mono;
    r.route = route;
    r.cross24 = cross24;
    r.decision = (accepted && !final_err) ? "accept" : "reject";
    if (reason && reason[0]) r.reason = reason;
    else if (final_err) r.reason = "score_error";
    else r.reason = "-";
    r.aux = (double)verify_diag_aux;
    r.complete = (double)verify_diag_complete;
    r.cnn = (double)verify_diag_cnn;
    r.cnn_skipped = verify_cnn_skipped ? 1 : 0;
    /* Not tracked at decision time -> null (init defaults). */
    route25_route2_config(&g2);
    r.guard2_thr_aux = (double)g2.min_aux;
    r.guard2_thr_complete = (double)g2.min_complete;
    r.review_ms = review_ms;
    diag25_format(line, sizeof line, &r);
    log_msg("%s\n", line);
}
/* ---- R25 [diag] read-only diagnostic scores: end ---- */

/* ---- audio pump thread: stdin -> both hm-kws stdin + ring buffer ---- */
#include "watch13.inc"
static void *audio_pump(void *arg) {
    (void)arg;
    uint8_t buf[4096];
    while (!g_done) {
        ssize_t r = read(STDIN_FILENO, buf, sizeof(buf));
        if (r < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (r == 0) break;
        if (ring_append_and_forward(buf, (size_t)r) != 0) break;
    }
    g_done = 1;
    if (g_live_stdin_fd >= 0) { close(g_live_stdin_fd); g_live_stdin_fd = -1; }
    if (g_run6_stdin_fd >= 0) { close(g_run6_stdin_fd); g_run6_stdin_fd = -1; }
    return NULL;
}

/* Build an argv for hm-kws.real with run6 model files substituted.
 * live_argv is the argv we received (argv[0]="./hm-kws.real", then the
 * live model args). We copy it and replace the --encoder/--decoder/
 * --joiner/--tokens values with the run6 paths.
 * Returns a malloc'd argv (caller frees), or NULL on failure.
 */
static char **build_run6_argv(int argc, char **argv, const char *run6_dir) {
    char **a = (char **)malloc(sizeof(char *) * (size_t)(argc + 1));
    if (!a) return NULL;
    a[0] = (char *)"./hm-kws.real";
    /* Build run6 file paths (malloc'd, leaked on purpose — process-lifetime). */
    char *enc = NULL, *dec = NULL, *joi = NULL, *tok = NULL;
    /* Extract the basenames from the live args, then prefix with run6_dir. */
    const char *enc_base = NULL, *dec_base = NULL, *joi_base = NULL, *tok_base = NULL;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--encoder") == 0 && i + 1 < argc) {
            const char *p = strrchr(argv[i+1], '/');
            enc_base = p ? p + 1 : argv[i+1];
        } else if (strcmp(argv[i], "--decoder") == 0 && i + 1 < argc) {
            const char *p = strrchr(argv[i+1], '/');
            dec_base = p ? p + 1 : argv[i+1];
        } else if (strcmp(argv[i], "--joiner") == 0 && i + 1 < argc) {
            const char *p = strrchr(argv[i+1], '/');
            joi_base = p ? p + 1 : argv[i+1];
        } else if (strcmp(argv[i], "--tokens") == 0 && i + 1 < argc) {
            const char *p = strrchr(argv[i+1], '/');
            tok_base = p ? p + 1 : argv[i+1];
        }
    }
    if (!enc_base || !dec_base || !joi_base || !tok_base) {
        free(a);
        return NULL;
    }
    size_t dl = strlen(run6_dir);
    enc = (char *)malloc(dl + strlen(enc_base) + 2);
    dec = (char *)malloc(dl + strlen(dec_base) + 2);
    joi = (char *)malloc(dl + strlen(joi_base) + 2);
    tok = (char *)malloc(dl + strlen(tok_base) + 2);
    if (!enc || !dec || !joi || !tok) { free(a); return NULL; }
    snprintf(enc, dl + strlen(enc_base) + 2, "%s/%s", run6_dir, enc_base);
    snprintf(dec, dl + strlen(dec_base) + 2, "%s/%s", run6_dir, dec_base);
    snprintf(joi, dl + strlen(joi_base) + 2, "%s/%s", run6_dir, joi_base);
    snprintf(tok, dl + strlen(tok_base) + 2, "%s/%s", run6_dir, tok_base);
    /* Copy live argv, substituting model paths. */
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--encoder") == 0 && i + 1 < argc) {
            a[i] = argv[i]; a[i+1] = enc; i++;
        } else if (strcmp(argv[i], "--decoder") == 0 && i + 1 < argc) {
            a[i] = argv[i]; a[i+1] = dec; i++;
        } else if (strcmp(argv[i], "--joiner") == 0 && i + 1 < argc) {
            a[i] = argv[i]; a[i+1] = joi; i++;
        } else if (strcmp(argv[i], "--tokens") == 0 && i + 1 < argc) {
            a[i] = argv[i]; a[i+1] = tok; i++;
        } else {
            a[i] = argv[i];
        }
    }
    a[argc] = NULL;
    return a;
}

int main(int argc, char **argv) {
    const char *e;
    if ((e = getenv("LOCAL_ONNX_PATH")) && *e) g_onnx_path = e;
    if ((e = getenv("VERIFIER_SEG_MS")) && *e) g_seg_ms = atoi(e);
    if ((e = getenv("VERIFIER_OFF")) && *e && strcmp(e, "0") != 0) g_verifier_off = 1;
    if ((e = getenv("RMS_THRESHOLD")) && *e) g_rms_threshold = atof(e);
    if ((e = getenv("VERIFIER_THRESHOLD_QUIET")) && *e) g_threshold_quiet = atof(e);
    if ((e = getenv("VERIFIER_THRESHOLD_TV")) && *e) g_threshold_tv = atof(e);
    if ((e = getenv("RUN6_OFF")) && *e && strcmp(e, "0") != 0) g_run6_off = 1;
    if ((e = getenv("RUN6_MODEL_DIR")) && *e) g_run6_model_dir = e;
    if ((e = getenv("DEDUP_MS")) && *e) g_dedup_ms = atol(e);
    if ((e = getenv("RMS_FLOOR")) && *e) g_rms_floor = atof(e);
    if ((e = getenv("RUN6_ONDEMAND")) && *e && strcmp(e, "0") == 0) g_run6_ondemand = 0;
    if ((e = getenv("RUN6_ON_RMS")) && *e) g_run6_on_rms = atof(e);
    if ((e = getenv("RUN6_OFF_RMS")) && *e) g_run6_off_rms = atof(e);
    if ((e = getenv("WAKE13_WEAK")) && *e) g_wake13_weak = atoi(e) != 0;
    if ((e = getenv("DUAL_ANCHOR")) && *e) g_dual_anchor = atoi(e) != 0;
    if ((e = getenv("VERIFIER_THREADS")) && *e) {
        int t = atoi(e);
        if (t > 0 && t <= 4) g_verify_threads = t;
    }
    gate_diag_init();
    log_msg("[R25] wake13_weak=%d dual_anchor=%d verify_threads=%d diag_scores=%d\n",
            g_wake13_weak, g_dual_anchor, g_verify_threads, g_diag_on);
    /* R25 GATEWAY_PCM_TEE: opt-in read-only PCM tee; unset/0 = fully off. */
    {
        PcmTeeConfig tee_cfg;
        if (pcmtee_config_from_env(&tee_cfg)) {
            if (pcmtee_start(&g_pcm_tee, &tee_cfg) != 0)
                log_msg("[pcm-tee] start failed; tee disabled\n");
        } else {
            const char *te = getenv("GATEWAY_PCM_TEE");
            if (te && *te && strcmp(te, "0") != 0)
                log_msg("[pcm-tee] GATEWAY_PCM_TEE set but TEE_PATH missing/too long; tee disabled\n");
        }
    }
    if (g_run6_on_rms <= g_run6_off_rms) { g_run6_on_rms = 0.005; g_run6_off_rms = 0.002; }
    if (g_seg_ms <= 0) g_seg_ms = 2500;
    if (g_run6_ondemand) {
        log_msg("[kws-gate-tm-local22] run6 on-demand ON (on=%.4f off=%.4f decay=%.3f); starts fed\n",
                g_run6_on_rms, g_run6_off_rms, (double)RUN6_DECAY);
    }

    signal(SIGPIPE, SIG_IGN);

    if (g_verifier_off || local_verify_cnn22_init(g_onnx_path, g_verify_threads) != 0) return 2; /* Check run6 model dir exists (encoder file as a probe). */
    int run6_ok = 0;
    if (!g_run6_off) {
        char probe[1024];
        snprintf(probe, sizeof(probe), "%s/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx", g_run6_model_dir);
        struct stat st;
        if (stat(probe, &st) == 0 && st.st_size > 1000000) {
            run6_ok = 1;
        } else {
            log_msg("[kws-gate-tm-local22] run6 model not found in %s; live-only mode\n", g_run6_model_dir);
        }
    }

    /* Build argv for live and run6. */
    char **live_argv = (char **)malloc(sizeof(char *) * (size_t)(argc + 1));
    if (!live_argv) return 1;
    live_argv[0] = (char *)"./hm-kws.real";
    for (int i = 1; i < argc; i++) live_argv[i] = argv[i];
    live_argv[argc] = NULL;

    char **run6_argv = NULL;
    if (run6_ok) {
        run6_argv = build_run6_argv(argc, argv, g_run6_model_dir);
        if (!run6_argv) {
            log_msg("[kws-gate-tm-local22] could not build run6 argv; live-only mode\n");
            run6_ok = 0;
        }
    }

    /* Pipes: to_live, from_live, to_run6, from_run6. */
    int to_live[2], from_live[2];
    if (pipe(to_live) != 0 || pipe(from_live) != 0) { perror("pipe"); return 1; }
    int to_run6[2], from_run6[2];
    if (run6_ok && (pipe(to_run6) != 0 || pipe(from_run6) != 0)) {
        perror("pipe run6");
        run6_ok = 0;
    }

    pid_t pid_live = fork();
    if (pid_live < 0) { perror("fork live"); return 1; }
    if (pid_live == 0) {
        dup2(to_live[0], STDIN_FILENO);
        dup2(from_live[1], STDOUT_FILENO);
        close(to_live[0]); close(to_live[1]);
        close(from_live[0]); close(from_live[1]);
        if (run6_ok) { close(to_run6[0]); close(to_run6[1]); close(from_run6[0]); close(from_run6[1]); }
        execv("./hm-kws.real", live_argv);
        perror("exec hm-kws.real (live)");
        _exit(127);
    }
    close(to_live[0]);
    close(from_live[1]);
    g_live_stdin_fd = to_live[1];
    int live_stdout_fd = from_live[0];

    pid_t pid_run6 = -1;
    int run6_stdout_fd = -1;
    if (run6_ok) {
        pid_run6 = fork();
        if (pid_run6 < 0) {
            perror("fork run6");
            run6_ok = 0;
        } else if (pid_run6 == 0) {
            dup2(to_run6[0], STDIN_FILENO);
            dup2(from_run6[1], STDOUT_FILENO);
            close(to_run6[0]); close(to_run6[1]);
            close(from_run6[0]); close(from_run6[1]);
            close(to_live[1]); close(from_live[0]);
            execv("./hm-kws.real", run6_argv);
            perror("exec hm-kws.real (run6)");
            _exit(127);
        } else {
            close(to_run6[0]);
            close(from_run6[1]);
            g_run6_stdin_fd = to_run6[1];
            run6_stdout_fd = from_run6[0];
            log_msg("[kws-gate-tm-local22] run6 detector started (pid %d)\n", (int)pid_run6);
        }
    }
    if (!run6_ok) {
        log_msg("[kws-gate-tm-local22] live-only mode (run6 unavailable)\n");
    }

    pthread_t pump;
    if (pthread_create(&pump, NULL, audio_pump, NULL) != 0) {
        perror("pthread_create");
        return 1;
    }

    /* Event loop: poll both stdout pipes, gate, forward. */
    FILE *ev_live = fdopen(live_stdout_fd, "r");
    FILE *ev_run6 = run6_ok ? fdopen(run6_stdout_fd, "r") : NULL;
    if (!ev_live) { perror("fdopen live"); return 1; }
    /* Use line-buffered reads via poll + getline on each FILE*.
     * Simpler: set both fds non-blocking and poll, then getline on the
     * ready one. getline on a FILE* with a non-blocking fd can return
     * short reads; instead we read with poll() and use a small line
     * buffer per stream, parsing complete lines. */
    /* For simplicity and robustness, use blocking getline in two threads
     * would complicate forwarding order; instead poll() + read() with
     * per-stream line accumulation. */
    char *line_live = NULL, *line_run6 = NULL;
    size_t cap_live = 0, cap_run6 = 0;
    /* Per-stream partial-line buffers. */
    char buf_live[8192], buf_run6[8192];
    size_t len_live = 0, len_run6 = 0;
    size_t seg_samples = (size_t)((int64_t)g_seg_ms * SAMPLE_RATE / 1000);
    size_t seg_bytes = seg_samples * BYTES_PER_SAMPLE;
    uint8_t *seg = (uint8_t *)malloc(seg_bytes ? seg_bytes : 1);
    if (!seg) return 1;

    struct pollfd pfds[2];
    int nfds = run6_ok ? 2 : 1;
    pfds[0].fd = live_stdout_fd; pfds[0].events = POLLIN;
    if (run6_ok) { pfds[1].fd = run6_stdout_fd; pfds[1].events = POLLIN; }

    int alt=0;
    pthread_t secondary;
    if(!run6_ok && !getenv("DISABLE_WAKE13") && pipe(altpipe)==0){
        if(fcntl(altpipe[1],F_SETFL,O_NONBLOCK)==0 &&
           pthread_create(&secondary,NULL,watch13,NULL)==0){
            alt=1;nfds=2;
            pfds[1].fd=altpipe[0];pfds[1].events=POLLIN;
            log_msg("[wake13] active\n");
        }else{close(altpipe[0]);close(altpipe[1]);}
    }
    int live_eof = 0, run6_eof = 0;
    while (!g_done && (!live_eof || (run6_ok && !run6_eof))) {
        int pr = poll(pfds, (nfds_t)nfds, 200);
        if (pr < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (pr == 0) continue; /* timeout; loop again */
        /* Process each ready fd. */
        for (int k = 0; k < nfds; k++) {
            if (!(pfds[k].revents & (POLLIN | POLLHUP | POLLERR))) continue;
            int is_run6 = (k == 1);
            int fd = pfds[k].fd;
            char *pbuf = is_run6 ? buf_run6 : buf_live;
            size_t *plen = is_run6 ? &len_run6 : &len_live;
            /* Read available bytes (non-blocking read would be ideal;
             * the fd is blocking but poll said data is ready, so a
             * read will return at least 1 byte without blocking long). */
            ssize_t r = read(fd, pbuf + *plen, sizeof(buf_live) - *plen - 1);
            if (r < 0) {
                if (errno == EINTR) continue;
                /* Treat as EOF for this stream. */
                if (is_run6) run6_eof = 1; else live_eof = 1;
                continue;
            }
            if (r == 0) {
                if (is_run6) run6_eof = 1; else live_eof = 1;
                continue;
            }
            *plen += (size_t)r;
            pbuf[*plen] = '\0';
            /* Extract complete lines. */
            char *start = pbuf;
            char *nl;
            while ((nl = strchr(start, '\n')) != NULL) {
                *nl = '\0';
                const char *line = start;
                /* Gate this event. */
                WakeEvent ev;
                int is_wake = parse_event(line, &ev);
                int forward = !is_wake;
                if (is_wake && ev.fed_samples >= 0) {
                    /* Approach 27b: re-sync run6's fed_samples to the
                     * absolute ring position. run6's counter counts only
                     * the audio it received, so after an OFF (starved)
                     * period it lags by the missed samples. Without this
                     * the gate extracts a silence segment and wrongly
                     * RMS-FLOOR-rejects real run6 hits. Live is always
                     * fed, so its fed_samples is already absolute. */
                    if (is_run6 && !alt && g_run6_ondemand) {
                        uint64_t abs_pos, run6_written;
                        pthread_mutex_lock(&g_ring_mu);
                        abs_pos = g_write_pos / BYTES_PER_SAMPLE;
                        run6_written = g_run6_written_samples;
                        pthread_mutex_unlock(&g_ring_mu);
                        uint64_t missed = (abs_pos > run6_written)
                            ? (abs_pos - run6_written) : 0;
                        ev.fed_samples = (long long)((uint64_t)ev.fed_samples + missed);
                    }
                    /* Extract segment + RMS. */
                    uint64_t end_byte = (uint64_t)ev.fed_samples * BYTES_PER_SAMPLE;
                    /* Use up to 160 ms of already-buffered context, without blocking capture. */
                    pthread_mutex_lock(&g_ring_mu);
                    uint64_t now_byte=g_write_pos;
                    pthread_mutex_unlock(&g_ring_mu);
                    if(!(alt && is_run6) && now_byte>end_byte){
                        uint64_t extra=now_byte-end_byte;
                        end_byte+=extra<5120?extra:5120;
                    }
                    uint64_t start_byte = (end_byte > seg_bytes) ? (end_byte - seg_bytes) : 0;
                    size_t got = ring_extract(start_byte, end_byte, seg);
                    /* Pad with silence to a full segment when the stream is
                     * shorter than seg_bytes (first candidate of a batch /
                     * stream start). This matches the offline segment builder
                     * (build_segment), which zero-pads the prefix, so the
                     * deployed segment is identical to the offline one. */
                    if (got < seg_bytes) {
                        memmove(seg + (seg_bytes - got), seg, got);
                        memset(seg, 0, seg_bytes - got);
                        got = seg_bytes;
                    }
                    double rms = pcm_rms(seg, got);
                    int is_tv = (rms >= g_rms_threshold);  /* log label only (Approach 22) */
                    /* Approach 22 UNION routing: verify candidates from BOTH
                     * detectors regardless of RMS. Threshold is per-SOURCE:
                     * live (l2) -> quiet threshold, run6 (L1) -> TV threshold.
                     * The RMS mode switch misrouted 8/40 snr6 TV targets. */
                    int use_event = 0;
                    double thr = 0.0;
                    if (!is_run6 && ev.l2_passed) {
                        use_event = 1;
                        thr = g_threshold_quiet;
                    } else if (is_run6) {
                        use_event = 1;
                        thr = g_threshold_tv;
                    }
                    if (!use_event) {
                        /* Live event without l2_passed: the live detector's
                         * own L2 already rejected it; suppress. */
                        forward = 0;
                    } else if (!is_run6 && fragmented21(line,g_seg_ms)) {
                        log_msg("[R21e] fragmented primary fed=%lld REJECT\n",ev.fed_samples);
                        forward=0;
                    } else if (rms < g_rms_floor) {
                        /* Approach 22 RMS FLOOR: a near-silent segment cannot
                         * be a real wake. Reject WITHOUT scoring and WITHOUT
                         * setting last_forward, so a silence accept can never
                         * DUP-suppress the real in-window trigger that follows
                         * (Approach 21 lost 2 quiet targets this way). */
                        log_msg("[kws-gate-tm-local22] %s fed=%lld rms=%.4f %s score=- RMS-FLOOR (<%.4f)\n",
                            is_run6 ? (alt ? "wake13" : "run6") : "live", ev.fed_samples, rms, is_tv ? "TV" : "quiet", g_rms_floor);
                        forward = 0;
                    } else if (g_last_forward_fed >= 0 &&
                               llabs(ev.fed_samples - g_last_forward_fed) <= (long long)g_dedup_ms * (SAMPLE_RATE / 1000)) {
                        /* Duplicate of an already-forwarded wake (the other
                         * detector fired on the same fixture). Suppress so
                         * the gateway sees one wake per fixture. */
                        log_msg("[kws-gate-tm-local22] %s fed=%lld rms=%.4f %s DUP (last_forward=%lld)\n",
                            is_run6 ? (alt ? "wake13" : "run6") : "live", ev.fed_samples, rms, is_tv ? "TV" : "quiet", g_last_forward_fed);
                        forward = 0;
                    } else if (got >= 32000) {
                        /* Common linear gain only for weak candidates. Preserve headroom. */
                        if (rms > 0 && rms < 0.025) {
                            int16_t *x = (int16_t *)seg;
                            int peak = 1;
                            for (size_t j=0;j<got/2;j++) if (abs(x[j])>peak) peak=abs(x[j]);
                            double gain = fmin(10.,fmin(0.025/rms,28000./peak));
                            if (gain>1.) for(size_t j=0;j<got/2;j++) x[j]=(int16_t)(x[j]*gain);
                        }
                        extern int wake13_review,dispersed21;
                        /* R24b: max_gap_ms >= 500 now raises the main-path
                         * completeness cutoff from 0.30 to 0.85 (verify11.c). */
                        dispersed21=!is_run6 && timing21(line,"\"max_gap_ms\"")>=500;
                        int extra=alt && is_run6;
                        int cross24=kws_cross24(line);
                        /* R25 dual anchor: watch13 weak-only candidates carry
                         * "alt_fed_samples" (tail anchor). Review the primary
                         * anchor exactly as before; only if it rejects and the
                         * tail anchor is plausible (later, <= 800 ms) review
                         * the second anchor. A tail-anchor ACCEPT rewrites the
                         * forwarded line's fed_samples/fed_ms to that anchor. */
                        long long alt_fed=extra ? kws_alt_fed(line) : -1;
                        int dual_ok=g_dual_anchor && extra &&
                            kws_dual_span_ok(ev.fed_samples,alt_fed);
                        int lat_repeat=lat_same_utterance(ev.fed_samples);
                        uint64_t t_rev0=lat_mono_ms(),w_rev0=lat_wall_ms();
                        uint64_t pos_rev=0;
                        int route_used=0,dual_passes=0,accepted=0,final_err=0,patched=0;
                        long long final_fed=ev.fed_samples;
                        double score=-1.0;
                        for(int pass=0; pass<2; pass++){
                            if(pass==1){
                                if(!dual_ok || accepted || final_err) break;
                                double rms2=0;
                                got=gate25_extract_segment(alt_fed,is_run6,alt,seg,seg_bytes,&rms2);
                                if(got<32000) break;
                                if(rms2 < g_rms_floor){ dual_ok=0; break; }
                                rms=rms2; is_tv=(rms>=g_rms_threshold);
                                dual_passes=1;
                                log_msg("[R25] dual-anchor pass=1 fed=%lld (primary=%lld) rms=%.4f %s\n",
                                    alt_fed,ev.fed_samples,rms,is_tv?"TV":"quiet");
                            }
                            int consensus=extra && strstr(line,"\"consensus\":1")!=NULL
                                && got>=12800 && pcm_rms(seg,12800)>=.20*pcm_rms(seg,got);
                            int overlap=extra && got>=12800 && rms>=.006 && pcm_rms(seg,12800)>=.20*pcm_rms(seg,got);
                            int base_route=kws_route_for(extra,consensus,overlap,
                                extra && strstr(line,"\"wake19\"")!=NULL,
                                extra && strstr(line,"\"strong19\":1")!=NULL);
                            route_used=kws_route_r24b(base_route,cross24);
                            wake13_review=route_used;
                            if(extra)log_msg("[r19] route=%d rms=%.5f cross24=%d%s\n",
                                route_used,rms,cross24,pass?" dual":"");
                            final_fed=(pass==0)?(long long)ev.fed_samples:alt_fed;
                            pthread_mutex_lock(&g_ring_mu);
                            pos_rev=g_write_pos/BYTES_PER_SAMPLE;
                            pthread_mutex_unlock(&g_ring_mu);
                            score=verifier_score(seg,got);
                            wake13_review=0;dispersed21=0;
                            if(score<0.0){ final_err=1; break; }
                            if(score>=thr){ accepted=1; break; }
                        }
                        uint64_t t_rev1=lat_mono_ms(),w_rev1=lat_wall_ms();
                        wake13_review=0;dispersed21=0;
                        const char *srcname = is_run6 ? (alt ? "wake13" : "run6") : "live";
                        if(final_err){
                            log_msg("[kws-gate-tm-local22] %s fed=%lld rms=%.4f %s score=? REJECT\n",
                                srcname, final_fed, rms, is_tv ? "TV" : "quiet");
                            forward = 0;
                        } else if(accepted){
                            if(final_fed != ev.fed_samples){
                                if(kws_patch_anchor(pbuf,plen,sizeof(buf_live),start,&nl,final_fed)==0){
                                    patched=1;
                                } else {
                                    log_msg("[R25] anchor rewrite failed; keep primary fed=%lld\n",
                                        ev.fed_samples);
                                    final_fed=ev.fed_samples;
                                }
                            }
                            log_msg("[kws-gate-tm-local22] %s fed=%lld rms=%.4f %s score=%.4f ACCEPT (>=%.2f)%s\n",
                                srcname, final_fed, rms, is_tv ? "TV" : "quiet", score, thr, dual_passes?" dual":"");
                            forward = 1;
                            g_last_forward_fed = final_fed;
                            ev.fed_samples = final_fed;
                            /* Suspect-tier fix (2026-12-13 21:56): run6
                             * suspect candidates that pass CNN >=0.80 were
                             * forwarded with tier=suspect, and Core's Tier-3
                             * gate dropped them (kws_suspect_wake_dropped)
                             * despite verification -- ACCEPT 0.9996, no wake.
                             * A CNN-verified wake is promoted to tier=real
                             * in the forwarded line. Unverified/fail-open
                             * paths keep their original tier. */
                            char *sus = strstr(start, "\"suspect\"");
                            if (sus) memcpy(sus, "\"real\"   ", 9);
                        } else {
                            log_msg("[kws-gate-tm-local22] %s fed=%lld rms=%.4f %s score=%.4f REJECT (<%.2f)%s reason=%s\n",
                                srcname, final_fed, rms, is_tv ? "TV" : "quiet", score, thr, dual_passes?" dual":"",
                                (verify11_reason && verify11_reason[0]) ? verify11_reason : "-");
                            forward = 0;
                        }
                        {
                            uint64_t t_dec=lat_mono_ms(),w_dec=lat_wall_ms();
                            pthread_mutex_lock(&g_ring_mu);
                            uint64_t pos_dec=g_write_pos/BYTES_PER_SAMPLE;
                            pthread_mutex_unlock(&g_ring_mu);
                            uint64_t used=(uint64_t)final_fed;
                            unsigned anchor_age_rev=(unsigned)((pos_rev>used?pos_rev-used:0)/16);
                            unsigned anchor_age_dec=(unsigned)((pos_dec>used?pos_dec-used:0)/16);
                            const char *dec_tag = final_err ? "score_error" : (forward ? "accept" : "reject");
                            if(forward)g_lat_accept++;
                            lat_note_review(ev.fed_samples,lat_repeat);
                            (void)patched;
                            log_msg("[lat] {\"stage\":\"kws_gate\",\"src\":\"%s\",\"route\":%d,\"cross24\":%d,"
                                "\"fed_ms\":%lld,\"anchor_age_review_ms\":%u,\"anchor_age_decision_ms\":%u,"
                                "\"review_ms\":%llu,\"decide_ms\":%llu,"
                                "\"review_start_wall_ms\":%llu,\"review_end_wall_ms\":%llu,"
                                "\"decision_wall_ms\":%llu,\"kw_end_wall_est_ms\":%llu,"
                                "\"score\":%.6g,\"decision\":\"%s\",\"repeat\":%d,\"dual\":%d,"
                                "\"reason\":\"%s\",\"cnn_skipped\":%d,"
                                "\"r_fbank_ms\":%.1f,\"r_ort_ms\":%.1f,\"r_cnn_ms\":%.1f,"
                                "\"r_aux_ms\":%.1f,\"r_complete_ms\":%.1f}\n",
                                srcname,
                                route_used,cross24,(long long)(used/16),
                                anchor_age_rev,anchor_age_dec,
                                (unsigned long long)(t_rev1-t_rev0),(unsigned long long)(t_dec-t_rev1),
                                (unsigned long long)w_rev0,(unsigned long long)w_rev1,
                                (unsigned long long)w_dec,
                                (unsigned long long)(w_dec>=anchor_age_dec?w_dec-anchor_age_dec:0),
                                score,dec_tag,lat_repeat,dual_passes,
                                (verify11_reason && verify11_reason[0]) ? verify11_reason : "-",
                                verify_cnn_skipped,
                                verify_stage_ms[0],verify_stage_ms[1],verify_stage_ms[2],
                                verify_stage_ms[3],verify_stage_ms[4]);
                            if (g_diag_on)
                                gate_diag_note_decision(route_used,cross24,accepted,final_err,
                                    final_err ? NULL : ((verify11_reason && verify11_reason[0]) ? verify11_reason : NULL),
                                    (int)(t_rev1-t_rev0));
                        }
                    } else {
                        forward = 0;
                    }
                }
                if (forward) {
                    /* Measure audio age at dispatch. The deployed Core also uses lag_ms
                     * for the ack deadline, so never overwrite lag_ms here. */
                    if(is_wake && ev.fed_samples>=0) {
                        pthread_mutex_lock(&g_ring_mu);
                        uint64_t dispatched=g_write_pos/BYTES_PER_SAMPLE;
                        pthread_mutex_unlock(&g_ring_mu);
                        uint64_t anchor=(uint64_t)ev.fed_samples;
                        unsigned age=(unsigned)((dispatched>anchor?dispatched-anchor:0)/16);
                        log_msg("[R21e] anchor_age_ms=%u source=%s\n",age,alt && is_run6?"aux":"primary");
                    }
                    /* Write the line + newline to gateway stdout. */
                    size_t n = strlen(line);
                    size_t off = 0;
                    /* Re-add the newline we stripped. */
                    char outbuf[8192];
                    size_t on = 0;
                    if (n + 1 < sizeof(outbuf)) {
                        memcpy(outbuf, line, n);
                        outbuf[n] = '\n';
                        on = n + 1;
                    } else {
                        /* Line too long; forward as-is without newline handling. */
                        on = 0;
                    }
                    if (on > 0) {
                        while (off < on) {
                            ssize_t w = write(STDOUT_FILENO, outbuf + off, on - off);
                            if (w < 0) {
                                if (errno == EINTR) continue;
                                g_done = 1;
                                break;
                            }
                            off += (size_t)w;
                        }
                    }
                }
                start = nl + 1;
            }
            /* Move leftover partial line to the front. */
            size_t rem = (size_t)((pbuf + *plen) - start);
            if (rem > 0) memmove(pbuf, start, rem);
            *plen = rem;
        }
        if (g_done) break;
    }
    g_done = 1;
    if(alt){
        __atomic_store_n(&end_alt,1,__ATOMIC_RELEASE);
        pthread_join(secondary,NULL);
        close(altpipe[0]);close(altpipe[1]);
    }
    pcmtee_stop(&g_pcm_tee);
    if(g_lat_reviews)
        log_msg("[lat] {\"stage\":\"kws_gate_summary\",\"reviews\":%lu,\"repeat_reviews\":%lu,"
            "\"repeat_ratio\":%.4f,\"accepted\":%lu}\n",
            g_lat_reviews,g_lat_repeat,
            (double)g_lat_repeat/(double)g_lat_reviews,g_lat_accept);
    int status = 0;
    /* Reap live child. */
    for (int i = 0; i < 50; i++) {
        pid_t r = waitpid(pid_live, &status, WNOHANG);
        if (r == pid_live) break;
        if (r < 0 && errno != EINTR) break;
        usleep(10000);
    }
    if (waitpid(pid_live, &status, WNOHANG) == 0) {
        kill(pid_live, SIGTERM);
        while (waitpid(pid_live, &status, 0) < 0 && errno == EINTR) { }
    }
    if (run6_ok && pid_run6 > 0) {
        int st6 = 0;
        for (int i = 0; i < 50; i++) {
            pid_t r = waitpid(pid_run6, &st6, WNOHANG);
            if (r == pid_run6) break;
            if (r < 0 && errno != EINTR) break;
            usleep(10000);
        }
        if (waitpid(pid_run6, &st6, WNOHANG) == 0) {
            kill(pid_run6, SIGTERM);
            while (waitpid(pid_run6, &st6, 0) < 0 && errno == EINTR) { }
        }
    }
    free(line_live); free(line_run6); free(seg); free(live_argv);
    (void)ev_live; (void)ev_run6; (void)cap_live; (void)cap_run6;
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 0;
}
