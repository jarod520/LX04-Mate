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

static float route25_route3(float cnn, float aux, float complete, int r7) {
    if (complete < 0.0f) return -1.0f;
    return (float)((aux >= .98f && complete >= .30f) ||
                   (aux >= .85f && cnn >= .0001f && complete >= .50f) ||
                   (r7 && aux >= .90f && complete >= .90f));
}

static float route25_route45(int review, float cnn, float aux, float complete) {
    if (complete < 0.0f) return -1.0f;
    return (float)(aux >= .90f && complete >= .50f &&
                   (review == 4 || cnn >= 1e-6f));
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

#endif /* ROUTE25_H */
