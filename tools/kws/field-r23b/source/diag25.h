/* diag25.h -- R25 [diag] read-only diagnostic score logging.
 *
 * Opt-in, default OFF. HM_DIAG_SCORES=1 (read once at startup by gate5.c)
 * enables one single-line [diag] record after each gate decision:
 *
 *   [diag] v=1 wall_ms=<epoch_ms> mono_ms=<monotonic_ms> route=<n>
 *     cross24=<0/1> decision=<accept/reject> reason=<string>
 *     aux=<0.000|null> complete=<0.000|null> cnn=<0.000|null>
 *     cnn_skipped=<0/1> peak_aux=<0.000|null> peak_aux_off_ms=<int|null>
 *     peak_complete=<0.000|null> peak_complete_off_ms=<int|null>
 *     guard2_thr_aux=<f> guard2_thr_complete=<f>
 *     tick_mask=<string|null> tick_missing=<int|null>
 *     window_complete=<0/1|null> review_ms=<int|null>
 *
 * (all on one line, fields separated by single spaces, in that order).
 *
 * Rules:
 *  - Strictly read-only: no decision, threshold, route or timing changes.
 *  - No audio, no transcript text, no PII.
 *  - Scores are 0..1 formatted %.3f. A score that was skipped or unavailable
 *    is printed as `null`, NEVER as 0 / 0.000. A genuinely computed 0.0 is
 *    printed as 0.000.
 *  - Rate limit: at most DIAG25_MAX_PER_HOUR (120) lines per fixed 1-hour
 *    monotonic-clock window (counter + window start, no heap allocation).
 *
 * Pure header: gate5.c uses the formatting/rate helpers directly and
 * test_gate.py compiles the exact same code.
 */
#ifndef DIAG25_H
#define DIAG25_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define DIAG25_VERSION 1
#define DIAG25_MAX_PER_HOUR 120
#define DIAG25_WINDOW_MS 3600000ULL

typedef struct {
    uint64_t win_start_ms;  /* monotonic ms at the start of the current window */
    int started;            /* 1 once a window has been opened */
    int count;              /* lines emitted in the current window */
    int suppressed;         /* lines dropped by the rate limiter (diagnostic) */
} Diag25;

/* Record of one gate decision. Negative scores / offsets, NULL strings and
 * -1 flags mean "unavailable / skipped" and are printed as null. */
typedef struct {
    uint64_t wall_ms;           /* CLOCK_REALTIME epoch ms */
    uint64_t mono_ms;           /* CLOCK_MONOTONIC ms */
    int route;
    int cross24;
    const char *decision;       /* "accept" or "reject" */
    const char *reason;         /* symbolic reason tag, or "-" */
    double aux;                 /* <0 => null */
    double complete;            /* <0 => null */
    double cnn;                 /* <0 => null */
    int cnn_skipped;            /* 0/1 */
    double peak_aux;            /* <0 => null */
    long long peak_aux_off_ms;  /* <0 => null */
    double peak_complete;       /* <0 => null */
    long long peak_complete_off_ms; /* <0 => null */
    double guard2_thr_aux;
    double guard2_thr_complete;
    const char *tick_mask;      /* NULL => null */
    long long tick_missing;     /* <0 => null */
    int window_complete;        /* <0 => null, else 0/1 */
    long long review_ms;        /* <0 => null */
} Diag25Record;

/* HM_DIAG_SCORES: only the exact string "1" enables it; unset / "0" / any
 * other value keeps it OFF. Read once at startup. */
static int diag25_env_enabled(const char *v) {
    return v && v[0] == '1' && v[1] == '\0';
}

static void diag25_init(Diag25 *d) {
    if (!d) return;
    d->win_start_ms = 0;
    d->started = 0;
    d->count = 0;
    d->suppressed = 0;
}

/* Fixed-window rate limiter: at most DIAG25_MAX_PER_HOUR allowed lines per
 * DIAG25_WINDOW_MS of monotonic time. Returns 1 if this line may be emitted. */
static int diag25_allow(Diag25 *d, uint64_t mono_ms) {
    if (!d) return 0;
    if (d->started && mono_ms < d->win_start_ms) {
        /* Clock moved backwards (should not happen with CLOCK_MONOTONIC). */
        d->win_start_ms = mono_ms;
        d->count = 0;
    }
    if (!d->started || mono_ms - d->win_start_ms >= DIAG25_WINDOW_MS) {
        d->started = 1;
        d->win_start_ms = mono_ms;
        d->count = 0;
    }
    if (d->count >= DIAG25_MAX_PER_HOUR) {
        d->suppressed++;
        return 0;
    }
    d->count++;
    return 1;
}

static void diag25_record_init(Diag25Record *r) {
    if (!r) return;
    memset(r, 0, sizeof *r);
    r->decision = "reject";
    r->reason = "-";
    r->aux = -1.0;
    r->complete = -1.0;
    r->cnn = -1.0;
    r->peak_aux = -1.0;
    r->peak_aux_off_ms = -1;
    r->peak_complete = -1.0;
    r->peak_complete_off_ms = -1;
    r->tick_mask = NULL;
    r->tick_missing = -1;
    r->window_complete = -1;
    r->review_ms = -1;
}

/* Copy a token string into out, replacing whitespace/control/non-ASCII bytes
 * with '_' so the record always stays on one line. Empty/NULL -> "-". */
static void diag25_clean_token(char *out, size_t n, const char *s) {
    size_t i = 0;
    if (!out || n == 0) return;
    if (!s || !s[0]) {
        snprintf(out, n, "-");
        return;
    }
    for (; s[i] && i + 1 < n; i++) {
        unsigned char c = (unsigned char)s[i];
        out[i] = (c <= 0x20 || c >= 0x7f) ? '_' : (char)c;
    }
    out[i] = '\0';
}

#define DIAG25_APPEND(...)                                                   \
    do {                                                                     \
        if (o < cap) {                                                       \
            int w_ = snprintf(out + o, cap - o, __VA_ARGS__);                \
            if (w_ > 0) o += (size_t)w_;                                     \
            if (o >= cap) o = cap - 1;                                       \
        }                                                                    \
    } while (0)

#define DIAG25_APPEND_SCORE(key, val)                                        \
    do {                                                                     \
        double v_ = (val);                                                   \
        if (v_ >= 0.0) {                                                     \
            if (v_ == 0.0) v_ = 0.0; /* normalise -0.0 to +0.0 */            \
            DIAG25_APPEND(" " key "=%.3f", v_);                              \
        } else {                                                             \
            DIAG25_APPEND(" " key "=null");                                  \
        }                                                                    \
    } while (0)

#define DIAG25_APPEND_INT(key, val)                                          \
    do {                                                                     \
        long long v_ = (long long)(val);                                     \
        if (v_ >= 0) DIAG25_APPEND(" " key "=%lld", v_);                     \
        else DIAG25_APPEND(" " key "=null");                                 \
    } while (0)

/* Format one [diag] line (without trailing newline). Returns the length. */
static size_t diag25_format(char *out, size_t cap, const Diag25Record *r) {
    size_t o = 0;
    char reason[64];
    char mask[64];
    if (!out || cap == 0 || !r) return 0;
    out[0] = '\0';
    diag25_clean_token(reason, sizeof reason, r->reason);
    diag25_clean_token(mask, sizeof mask, r->tick_mask);
    DIAG25_APPEND("[diag] v=%d", DIAG25_VERSION);
    DIAG25_APPEND(" wall_ms=%llu", (unsigned long long)r->wall_ms);
    DIAG25_APPEND(" mono_ms=%llu", (unsigned long long)r->mono_ms);
    DIAG25_APPEND(" route=%d", r->route);
    DIAG25_APPEND(" cross24=%d", r->cross24 ? 1 : 0);
    DIAG25_APPEND(" decision=%s", (r->decision && r->decision[0]) ? r->decision : "reject");
    DIAG25_APPEND(" reason=%s", reason);
    DIAG25_APPEND_SCORE("aux", r->aux);
    DIAG25_APPEND_SCORE("complete", r->complete);
    DIAG25_APPEND_SCORE("cnn", r->cnn);
    DIAG25_APPEND(" cnn_skipped=%d", r->cnn_skipped ? 1 : 0);
    DIAG25_APPEND_SCORE("peak_aux", r->peak_aux);
    DIAG25_APPEND_INT("peak_aux_off_ms", r->peak_aux_off_ms);
    DIAG25_APPEND_SCORE("peak_complete", r->peak_complete);
    DIAG25_APPEND_INT("peak_complete_off_ms", r->peak_complete_off_ms);
    DIAG25_APPEND(" guard2_thr_aux=%.2f", r->guard2_thr_aux);
    DIAG25_APPEND(" guard2_thr_complete=%.2f", r->guard2_thr_complete);
    if (r->tick_mask) DIAG25_APPEND(" tick_mask=%s", mask);
    else DIAG25_APPEND(" tick_mask=null");
    DIAG25_APPEND_INT("tick_missing", r->tick_missing);
    if (r->window_complete >= 0)
        DIAG25_APPEND(" window_complete=%d", r->window_complete ? 1 : 0);
    else
        DIAG25_APPEND(" window_complete=null");
    DIAG25_APPEND_INT("review_ms", r->review_ms);
    return o;
}

#endif /* DIAG25_H */
