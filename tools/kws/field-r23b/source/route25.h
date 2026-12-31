/* route25.h -- R25 pure route-decision helpers shared by verify11.c and
 * test_gate.py. Keeping the formulas here lets the C gate call them directly
 * and the Python test harness compile the exact same expressions.
 *
 * route25_route3 is the R24b route 3 / route 7 (background + cross24) gate:
 *   (aux >= .98 && complete >= .30)                         clause 1
 *   || (aux >= .85 && cnn >= 1e-4 && complete >= .50)       clause 2
 *   || (r7 && aux >= .90 && complete >= .90)                clause 3 (R24b)
 * Rejection reason tags are emitted to stderr / [lat] so the next replay
 * shows which clause rejected each spike candidate (Muse R25 open question).
 */
#ifndef ROUTE25_H
#define ROUTE25_H

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>

static float route25_route3(float cnn, float aux, float complete, int r7) {
    if (complete < 0.0f) return -1.0f;
    return (float)((aux >= .98f && complete >= .30f) ||
                   (aux >= .85f && cnn >= .0001f && complete >= .50f) ||
                   (r7 && aux >= .90f && complete >= .90f));
}

/* R25.1 route3/route7 cnn floor (env-gated: ROUTE37_MIN_CNN=<prob>).
 * Default 0.0 = disabled (preserves R24b/R25 behavior). When enabled,
 * accepts via c1/c3 also require cnn >= min_cnn (so verify11.c computes cnn). */
static float route25_route3_min_cnn(void);
static float route25_route3_guarded(float cnn, float aux, float complete,
                                    int r7, float min_cnn) {
    if (complete < 0.0f) return -1.0f;
    if (min_cnn > 0.0f && cnn < min_cnn) return 0.0f;
    return route25_route3(cnn, aux, complete, r7);
}

static float route25_route45(int review, float cnn, float aux, float complete) {
    if (complete < 0.0f) return -1.0f;
    return (float)(aux >= .90f && complete >= .50f &&
                   (review == 4 || cnn >= 1e-6f));
}

/* R25.1 route4 cnn check (env-gated: ROUTE4_CHECK_CNN=1 or ROUTE4_MIN_CNN=<p>).
 * Default 0.0 = disabled (preserves route4 cnn-skip behavior). When enabled,
 * route4 runs cnn_head_score and rejects cnn < min_cnn (e.g. 1e-6 to match route5). */
static float route25_route4_min_cnn(void);
static float route25_route45_guarded(int review, float cnn, float aux,
                                     float complete, float r4_min_cnn) {
    if (complete < 0.0f) return -1.0f;
    if (aux < .90f || complete < .50f) return 0.0f;
    if (review == 5) return (float)(cnn >= 1e-6f);
    if (review == 4 && r4_min_cnn > 0.0f) return (float)(cnn >= r4_min_cnn);
    return 1.0f;
}

/* Symbolic reason tag: "accept_c1|c3" or
 * "rej|c1:aux+comp|c2:cnn|c3:comp", safe for JSON strings. */
static void route25_route3_reason(float cnn, float aux, float complete, int r7,
                                  char *out, size_t n) {
    int c1, c2, c3;
    size_t o = 0;
    if (!out || n == 0) return;
    if (complete < 0.0f) {
        snprintf(out, n, "complete_neg");
        return;
    }
    c1 = (aux >= .98f && complete >= .30f);
    c2 = (aux >= .85f && cnn >= .0001f && complete >= .50f);
    c3 = (r7 && aux >= .90f && complete >= .90f);
    if (c1 || c2 || c3) {
        if (c1 && c3) snprintf(out, n, "accept_c1+c3");
        else if (c1) snprintf(out, n, "accept_c1");
        else if (c2) snprintf(out, n, "accept_c2");
        else snprintf(out, n, "accept_c3");
        return;
    }
    o += (size_t)snprintf(out + o, n - o, "rej");
    if (!c1) {
        o += (size_t)snprintf(out + o, n - o, "|c1");
        if (aux < .98f) o += (size_t)snprintf(out + o, n - o, ":aux");
        if (complete < .30f) o += (size_t)snprintf(out + o, n - o, ":comp");
    }
    if (!c2) {
        o += (size_t)snprintf(out + o, n - o, "|c2");
        if (aux < .85f) o += (size_t)snprintf(out + o, n - o, ":aux");
        if (cnn < .0001f) o += (size_t)snprintf(out + o, n - o, ":cnn");
        if (complete < .50f) o += (size_t)snprintf(out + o, n - o, ":comp");
    }
    if (r7 && !c3) {
        o += (size_t)snprintf(out + o, n - o, "|c3");
        if (aux < .90f) o += (size_t)snprintf(out + o, n - o, ":aux");
        if (complete < .90f) o += (size_t)snprintf(out + o, n - o, ":comp");
    }
}

static void route25_route45_reason(int review, float cnn, float aux,
                                   float complete, char *out, size_t n) {
    if (!out || n == 0) return;
    if (complete < 0.0f) snprintf(out, n, "complete_neg");
    else if (aux < .90f) snprintf(out, n, "rej|aux<.90");
    else if (complete < .50f) snprintf(out, n, "rej|complete<.50");
    else if (review == 5 && cnn < 1e-6f) snprintf(out, n, "rej|cnn<1e-6");
    else snprintf(out, n, "accept");
}

static void route25_route45_guarded_reason(int review, float cnn, float aux,
                                           float complete, float r4_min_cnn,
                                           char *out, size_t n) {
    if (!out || n == 0) return;
    if (complete < 0.0f) snprintf(out, n, "complete_neg");
    else if (aux < .90f) snprintf(out, n, "rej|aux<.90");
    else if (complete < .50f) snprintf(out, n, "rej|complete<.50");
    else if (review == 5 && cnn < 1e-6f) snprintf(out, n, "rej|cnn<1e-6");
    else if (review == 4 && r4_min_cnn > 0.0f && cnn < r4_min_cnn)
        snprintf(out, n, "rej|r4_cnn");
    else snprintf(out, n, "accept");
}

/* ---- R25 route 2 (route2_consensus) guard -------------------------------
 * 2026-12-22 08:46:56 living-room false wake went through route 2 with
 * aux=0.0017, complete=0.044 (peak=14.96); before this guard route 2
 * accepted any complete >= 0 without looking at aux/completeness magnitude
 * (see verify11.c r==2 branch).
 *
 * Pure logic + env parsing:
 *   ROUTE2_GUARD=1           preset ROUTE2_MIN_AUX=0.20, ROUTE2_MIN_COMPLETE=0.20
 *   ROUTE2_MIN_AUX=<float>   reject when aux < min (default 0.0 = disabled)
 *   ROUTE2_MIN_COMPLETE=<f>  reject when complete < min (default 0.0)
 * Explicit values override the preset field by field. Invalid values
 * (non-numeric, trailing junk, negative, >1) are ignored. With no env the
 * guard is a no-op: aux >= 0 and complete >= 0 always pass, matching the
 * pre-R25 behavior pinned by test_gate.py r24b.34. complete < 0 keeps the
 * -1 error sentinel (reason complete_neg).
 */
#define ROUTE25_ROUTE2_PRESET_MIN_AUX 0.20f
#define ROUTE25_ROUTE2_PRESET_MIN_COMPLETE 0.20f

typedef struct {
    float min_aux;
    float min_complete;
} Route25Route2Guard;

/* Parse a finite probability threshold in [0, 1]; returns 1 on success. */
static int route25_parse_prob01(const char *s, float *out) {
    char *end = NULL;
    float v;
    if (!s || !*s) return 0;
    v = strtof(s, &end);
    if (end == s) return 0;
    while (*end == ' ' || *end == '\t' || *end == '\n' || *end == '\r') end++;
    if (*end != '\0') return 0;
    if (v < 0.0f || v > 1.0f) return 0; /* v < 0 is also true for NaN */
    *out = v;
    return 1;
}

static void route25_route2_config(Route25Route2Guard *cfg) {
    const char *g = getenv("ROUTE2_GUARD");
    float v;
    if (!cfg) return;
    cfg->min_aux = 0.0f;
    cfg->min_complete = 0.0f;
    if (g && g[0] == '1' && g[1] == '\0') {
        cfg->min_aux = ROUTE25_ROUTE2_PRESET_MIN_AUX;
        cfg->min_complete = ROUTE25_ROUTE2_PRESET_MIN_COMPLETE;
    }
    if (getenv("ROUTE_GUARD_STRICT") &&
        getenv("ROUTE_GUARD_STRICT")[0] == '1' &&
        getenv("ROUTE_GUARD_STRICT")[1] == '\0') {
        cfg->min_aux = 0.85f;
        cfg->min_complete = 0.50f;
    }
    if (route25_parse_prob01(getenv("ROUTE2_MIN_AUX"), &v))
        cfg->min_aux = v;
    if (route25_parse_prob01(getenv("ROUTE2_MIN_COMPLETE"), &v))
        cfg->min_complete = v;
}

/* R25.1 route4 / route3+7 / route1 guards (all default off).
 *   ROUTE4_CHECK_CNN=1   preset ROUTE4_MIN_CNN=1e-6 (matches route5 floor)
 *   ROUTE4_MIN_CNN=<p>   explicit [0,1] floor for route4 (0 = disabled)
 *   ROUTE37_MIN_CNN=<p>  explicit [0,1] floor for route3/route7 (0 = disabled)
 *   ROUTE1_MIN_CNN=<p>   explicit [0,1] floor for route1 (0 = disabled) */
static float route25_route4_min_cnn(void) {
    const char *g = getenv("ROUTE4_CHECK_CNN");
    float v = 0.0f;
    if (g && g[0] == '1' && g[1] == '\0') v = 1e-6f;
    if (route25_parse_prob01(getenv("ROUTE4_MIN_CNN"), &v)) return v;
    return v;
}

static float route25_route3_min_cnn(void) {
    float v = 0.0f;
    if (route25_parse_prob01(getenv("ROUTE37_MIN_CNN"), &v)) return v;
    return 0.0f;
}

static float route25_route1_min_cnn(void) {
    float v = 0.0f;
    if (route25_parse_prob01(getenv("ROUTE1_MIN_CNN"), &v)) return v;
    return 0.0f;
}

/* R25.1 strict preset (all 4 guards active, reversible via env):
 *   ROUTE_GUARD_STRICT=1 ->
 *     route2: aux>=0.85, complete>=0.50 (unless ROUTE2_MIN_* override)
 *     route4: cnn>=1e-6                 (unless ROUTE4_MIN_CNN override)
 *     route3/7: cnn>=1e-6               (unless ROUTE37_MIN_CNN override)
 *     route1: cnn>=1e-6                 (unless ROUTE1_MIN_CNN override) */
static int route25_strict_enabled(void) {
    const char *s = getenv("ROUTE_GUARD_STRICT");
    return (s && s[0] == '1' && s[1] == '\0');
}

static float route25_route4_min_cnn_eff(void) {
    float v = 0.0f;
    if (route25_strict_enabled()) v = 1e-6f;
    const char *g = getenv("ROUTE4_CHECK_CNN");
    if (g && g[0] == '1' && g[1] == '\0') v = 1e-6f;
    if (route25_parse_prob01(getenv("ROUTE4_MIN_CNN"), &v)) return v;
    return v;
}

static float route25_route3_min_cnn_eff(void) {
    float v = route25_strict_enabled() ? 1e-6f : 0.0f;
    if (route25_parse_prob01(getenv("ROUTE37_MIN_CNN"), &v)) return v;
    return v;
}

static float route25_route1_min_cnn_eff(void) {
    float v = route25_strict_enabled() ? 1e-6f : 0.0f;
    if (route25_parse_prob01(getenv("ROUTE1_MIN_CNN"), &v)) return v;
    return v;
}

/* R25.2 route0 weak_agree override (default preserves R24b/R25: 0.98 / 0.0).
 *   ROUTE0_WEAK_AUX=<p>           aux floor on route0 when cnn < 1e-4
 *   ROUTE0_WEAK_MIN_COMPLETE=<p>  completeness floor on route0 when cnn < 1e-4 */
static float route25_route0_weak_aux(void) {
    float v = 0.98f;
    if (route25_parse_prob01(getenv("ROUTE0_WEAK_AUX"), &v)) return v;
    return 0.98f;
}

static float route25_route0_weak_min_complete(void) {
    float v = 0.0f;
    if (route25_parse_prob01(getenv("ROUTE0_WEAK_MIN_COMPLETE"), &v)) return v;
    return 0.0f;
}

static float route25_route2_guard(float aux, float complete,
                                  float min_aux, float min_complete) {
    if (complete < 0.0f) return -1.0f;
    if (aux < min_aux || complete < min_complete) return 0.0f;
    return 1.0f;
}

/* Accept: "route2_consensus"; sentinel: "complete_neg"; guard rejects:
 * "route2_low_aux" / "route2_low_complete" / "route2_low_both". */
static void route25_route2_reason(float aux, float complete,
                                  float min_aux, float min_complete,
                                  char *out, size_t n) {
    int low_aux, low_complete;
    if (!out || n == 0) return;
    if (complete < 0.0f) {
        snprintf(out, n, "complete_neg");
        return;
    }
    low_aux = (aux < min_aux);
    low_complete = (complete < min_complete);
    if (low_aux && low_complete) snprintf(out, n, "route2_low_both");
    else if (low_aux) snprintf(out, n, "route2_low_aux");
    else if (low_complete) snprintf(out, n, "route2_low_complete");
    else snprintf(out, n, "route2_consensus");
}

#endif /* ROUTE25_H */
