/* gate25.h -- R25 dual-anchor gate helpers (pure, shared with test_gate.py).
 *
 * Candidate lines from `watch13.inc` carry `"alt_fed_samples":<samples>` when
 * a weak/spike ticket produced a tail anchor different from the spike anchor.
 * The gate reviews the primary anchor first (unchanged normal path); if that
 * review rejects and the span is plausible, it extracts and reviews the tail
 * anchor too. On a tail-anchor ACCEPT the forwarded JSON line is rewritten to
 * the accepted anchor (fed_samples / fed_ms) so the gateway and Core see the
 * real word-end time.
 */
#ifndef GATE25_H
#define GATE25_H

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Spike anchor is at most 5 hops behind trigger hop end; tail anchor is at
 * most 4 hops after it -> 9 hops total. Allow 10 hops (800 ms). */
#define KWS_DUAL_MAX_HOPS 10
#define KWS_DUAL_MAX_SAMPLES (KWS_DUAL_MAX_HOPS * 1280)

/* Parse a non-negative integer field `key` (quoted, without colon) from a
 * JSON line. Missing/quoted/negative/malformed returns -1. */
static long long kws25_int_field(const char *s, const char *key) {
    const char *p = strstr(s, key);
    char *end = NULL;
    long long v;
    if (!p) return -1;
    p += strlen(key);
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') p++;
    if (*p++ != ':') return -1;
    while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') p++;
    if (*p < '0' || *p > '9') return -1;
    v = strtoll(p, &end, 10);
    if (end == p || v < 0) return -1;
    while (*end == ' ' || *end == '\t' || *end == '\n' || *end == '\r') end++;
    if (*end != ',' && *end != '}') return -1;
    return v;
}

static long long kws_alt_fed(const char *line) {
    return kws25_int_field(line, "\"alt_fed_samples\"");
}

static int kws_dual_span_ok(long long primary, long long alt) {
    return primary >= 0 && alt > primary &&
           (alt - primary) <= (long long)KWS_DUAL_MAX_SAMPLES;
}

/* In-place rewrite of an unsigned integer field in the JSON line that lives
 * at buf[line..*plen] (NUL-terminated at *pnl). Shifts the remainder of the
 * stream buffer when the digit count changes; refuses if it would overflow. */
static int kws25_json_set_uint(char *buf, size_t *plen, size_t cap,
                               char *line, char **pnl,
                               const char *key, unsigned long long v) {
    const char *p = strstr(line, key);
    const char *d0, *d1;
    char num[32];
    int nlen;
    long long delta;
    if (!p || p > *pnl) return -1;
    p += strlen(key);
    while (*p == ' ' || *p == '\t') p++;
    if (*p++ != ':') return -1;
    while (*p == ' ' || *p == '\t') p++;
    if (*p < '0' || *p > '9') return -1;
    d0 = p;
    while (*p >= '0' && *p <= '9') p++;
    d1 = p;
    if (d1 > *pnl) return -1;
    nlen = snprintf(num, sizeof num, "%llu", v);
    if (nlen <= 0 || (size_t)nlen >= sizeof num) return -1;
    delta = (long long)nlen - (long long)(d1 - d0);
    if (delta > 0 && (size_t)((long long)*plen + delta) >= cap) return -1;
    if (delta != 0) {
        memmove((char *)d1 + delta, d1,
                (size_t)((buf + *plen) - d1) + 1);
        *plen = (size_t)((long long)*plen + delta);
        *pnl = (char *)((long long)*pnl + delta);
    }
    memcpy((char *)d0, num, (size_t)nlen);
    return 0;
}

static int kws_patch_anchor(char *buf, size_t *plen, size_t cap,
                            char *line, char **pnl, long long fed) {
    unsigned long long f;
    if (fed < 0) return -1;
    f = (unsigned long long)fed;
    if (kws25_json_set_uint(buf, plen, cap, line, pnl,
                            "\"fed_samples\"", f) != 0) return -1;
    if (kws25_json_set_uint(buf, plen, cap, line, pnl,
                            "\"fed_ms\"", f / 16ULL) != 0) return -1;
    return 0;
}

#endif /* GATE25_H */
