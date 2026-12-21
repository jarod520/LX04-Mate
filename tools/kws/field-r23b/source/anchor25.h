/* anchor25.h -- R25 dual-anchor / strong-anchor retention state machine.
 *
 * Pure (no audio, no I/O) so `test_gate.py` can drive it with synthetic
 * wake13/wake19 logit frames. `watch13.inc` feeds it one 80 ms hop at a time.
 *
 * Background (Muse R25 replay, 2026-12-22):
 *  - `gate-weak` relaxed the wake13 ticket to "peak >= 8 and one companion
 *    frame > 5" (a spike). That rescued 4/4 spike positives with zero new
 *    negatives, but two problems appeared:
 *      (1) a weak ticket fires earlier than the strong ticket and used to
 *          overwrite the anchor with its early peak frame (audit12-91 moved
 *          its anchor, aux dropped to 0.877);
 *      (2) a weak-only candidate has one anchor at the spike frame; the
 *          phrase tail can sit 1-4 hops later.
 *
 * R25 behaviour:
 *  - Strong ticket (votes >= 3 frames > 7 in last 6) is unchanged; when
 *    `weak == 0` every transition is exactly R23b/R24b.
 *  - Weak/spike ticket opens the same 5-hop wait window without blocking a
 *    later strong ticket. If a strong ticket arrives inside the window it
 *    UPGRADES the candidate: anchor = strong ticket's anchor, wait restarts
 *    (5 -> 4 hops after the hop), weak_only cleared. The emitted candidate is
 *    then identical to the one R23b would have produced from the strong hop.
 *  - For a weak-only candidate, `alt_anchor` tracks the last hop whose wake13
 *    logit is still > 5 inside the look-ahead window (the tail anchor).
 *    `anchor25_step` reports `*out_alt = 1` at emission when the tail anchor
 *    differs from the spike anchor; the gate then reviews both anchors.
 */
#ifndef ANCHOR25_H
#define ANCHOR25_H

#include <stdint.h>
#include <string.h>

#define ANCHOR25_HOP 1280       /* 80 ms @ 16 kHz */
#define ANCHOR25_WAIT13 5       /* decremented on trigger hop -> 4 hops look-ahead */
#define ANCHOR25_WAIT19 6       /* decremented on trigger hop -> 5 hops look-ahead */

typedef struct {
    int waiting;        /* hops left before emission (0 = idle) */
    int fast_path;      /* 1 = wake19 ticket, 0 = wake13 ticket */
    int strong;         /* wake13 consensus: >= 4 of last 6 frames > 11 */
    int cross24;        /* wake19 also agreed inside this wait window */
    int weak_only;      /* R25: candidate opened by a weak/spike ticket only */
    int has_strong;     /* R25: opened by (or upgraded to) a strong ticket */
    uint64_t anchor;    /* primary anchor, samples */
    uint64_t alt_anchor;/* R25: tail anchor for dual review (== anchor if none) */
    float peak;         /* max logit of the winning ticket */
} Anchor25;

static void anchor25_reset(Anchor25 *s) {
    memset(s, 0, sizeof *s);
}

/* gate-weak spike ticket: one frame >= 8 AND at least one companion frame
 * > 5 among the last 6 (ge5 counts the peak frame itself, so >= 2). */
static int anchor25_is_spike(float best, int ge5) {
    return best >= 8.f && ge5 >= 2;
}

/* Advance one 80 ms hop. Returns 1 when a candidate is ready to emit.
 *
 * Inputs over the last 6 hops:
 *   votes   # wake13 frames > 7      high  # wake13 frames > 11
 *   best    max wake13 logit         off   age (hops) of best frame
 *   ge5     # wake13 frames > 5      v_now wake13 logit of this hop
 *   nv      # wake19 frames > 5      mx    max wake19 logit (mx_ge6 = mx >= 6)
 *   of      age (hops) of mx frame
 *   weak    1 to allow the R25 spike ticket (WAKE13_WEAK), 0 = baseline
 * `out_alt` is set to 1 when a weak-only candidate should be dual-reviewed
 * at `s->alt_anchor`. Caller reads fields then calls anchor25_reset(). */
static int anchor25_step(Anchor25 *s, uint64_t end,
                         int votes, int high, float best, int off,
                         int ge5, float v_now,
                         int nv, float mx, int mx_ge6, int of,
                         int weak, int *out_alt) {
    if (out_alt) *out_alt = 0;

    if ((!s->waiting || s->fast_path) && votes >= 3) {
        /* Strong wake13 ticket (baseline). */
        s->fast_path = 0;
        s->cross24 = 0;
        s->anchor = end - (uint64_t)off * (uint64_t)ANCHOR25_HOP;
        s->alt_anchor = s->anchor;
        s->peak = best;
        s->strong = 0;
        s->waiting = ANCHOR25_WAIT13;
        s->weak_only = 0;
        s->has_strong = 1;
    } else if (!s->waiting && weak && anchor25_is_spike(best, ge5)) {
        /* R25 weak/spike ticket: opens a wait window but leaves the strong
         * path free to upgrade it during the window. */
        s->fast_path = 0;
        s->cross24 = 0;
        s->anchor = end - (uint64_t)off * (uint64_t)ANCHOR25_HOP;
        s->alt_anchor = s->anchor;
        s->peak = best;
        s->strong = 0;
        s->waiting = ANCHOR25_WAIT13;
        s->weak_only = 1;
        s->has_strong = 0;
    } else if (s->waiting && !s->fast_path && s->weak_only && votes >= 3) {
        /* R25 strong-anchor retention: upgrade inside the weak look-ahead.
         * Restart the baseline 5-hop wait so the emitted candidate is exactly
         * the baseline candidate from this strong hop (audit12-91). */
        s->cross24 = 0;
        s->anchor = end - (uint64_t)off * (uint64_t)ANCHOR25_HOP;
        s->alt_anchor = s->anchor;
        s->peak = best;
        s->strong = 0;
        s->waiting = ANCHOR25_WAIT13;
        s->weak_only = 0;
        s->has_strong = 1;
    }

    if (!s->waiting && nv >= 3 && mx_ge6) {
        /* wake19 ticket (baseline). */
        s->fast_path = 1;
        s->cross24 = 0;
        s->anchor = end - (uint64_t)of * (uint64_t)ANCHOR25_HOP;
        s->alt_anchor = s->anchor;
        s->peak = mx;
        s->strong = 0;
        s->waiting = ANCHOR25_WAIT19;
        s->weak_only = 0;
        s->has_strong = 0;
    }

    if (s->waiting && !s->fast_path && high >= 4) s->strong = 1;
    if (s->waiting && !s->fast_path && nv >= 3 && mx_ge6) s->cross24 = 1;

    /* R25 dual anchor: for a weak-only candidate track the last hop whose
     * wake13 logit is still > 5 inside the look-ahead window. */
    if (s->waiting && !s->fast_path && s->weak_only &&
        v_now > 5.f && end > s->alt_anchor) {
        s->alt_anchor = end;
    }

    if (s->waiting && --s->waiting == 0) {
        if (s->weak_only && s->alt_anchor != s->anchor && out_alt) *out_alt = 1;
        return 1;
    }
    return 0;
}

#endif /* ANCHOR25_H */
