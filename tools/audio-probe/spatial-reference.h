#ifndef LX04_SPATIAL_REFERENCE_H
#define LX04_SPATIAL_REFERENCE_H

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "kiss_fftr.h"

#define SPATIAL_N 512
#define SPATIAL_HOP 128
#define SPATIAL_BINS (SPATIAL_N / 2 + 1)

struct spatial_reference {
    kiss_fftr_cfg forward, inverse;
    kiss_fft_cpx weight[SPATIAL_BINS];
    float gain, knee;
    float taper[SPATIAL_N], mid[SPATIAL_N], side[SPATIAL_N];
    float sum[SPATIAL_N], norm[SPATIAL_N];
    unsigned used, trim;
};

static void spatial_release(struct spatial_reference *reference) {
    free(reference->forward);
    free(reference->inverse);
}

static int spatial_init(struct spatial_reference *reference, const char *path) {
    FILE *profile = fopen(path, "rb");
    if (!profile) return -1;
    const size_t bins = fread(reference->weight, sizeof(reference->weight[0]), SPATIAL_BINS, profile);
    const size_t gain = fread(&reference->gain, sizeof(reference->gain), 1, profile);
    const size_t knee = fread(&reference->knee, sizeof(reference->knee), 1, profile);
    const int trailing = fgetc(profile);
    const int io_failed = ferror(profile);
    fclose(profile);
    if (bins != SPATIAL_BINS || gain != 1 || knee != 1 || trailing != EOF || io_failed ||
        !isfinite(reference->gain) || reference->gain <= 0 || reference->gain > 2048 ||
        !isfinite(reference->knee) || reference->knee <= 0 || reference->knee >= 32760) return -1;
    for (unsigned i = 0; i < SPATIAL_BINS; ++i) {
        if (!isfinite(reference->weight[i].r) || !isfinite(reference->weight[i].i) ||
            hypotf(reference->weight[i].r, reference->weight[i].i) > 2.001f) return -1;
    }
    reference->forward = kiss_fftr_alloc(SPATIAL_N, 0, NULL, NULL);
    reference->inverse = kiss_fftr_alloc(SPATIAL_N, 1, NULL, NULL);
    if (!reference->forward || !reference->inverse) {
        spatial_release(reference);
        return -1;
    }
    reference->used = reference->trim = SPATIAL_N / 2;
    for (unsigned i = 0; i < SPATIAL_N; ++i) {
        reference->taper[i] = sinf(3.14159265358979323846f * i / (SPATIAL_N - 1));
    }
    return 0;
}

// Return one complete hop once enough input is available. The returned samples
// start at the capture's first frame. Initial zero padding is not emitted.
static unsigned spatial_push(struct spatial_reference *reference, int16_t left, int16_t right,
                             int16_t output[SPATIAL_HOP]) {
    reference->mid[reference->used] = ((int32_t)left + right) * 0.5f;
    reference->side[reference->used++] = ((int32_t)left - right) * 0.5f;
    if (reference->used != SPATIAL_N) return 0;

    float windowed[SPATIAL_N];
    kiss_fft_cpx mid[SPATIAL_BINS], side[SPATIAL_BINS];
    for (unsigned i = 0; i < SPATIAL_N; ++i) windowed[i] = reference->mid[i] * reference->taper[i];
    kiss_fftr(reference->forward, windowed, mid);
    for (unsigned i = 0; i < SPATIAL_N; ++i) windowed[i] = reference->side[i] * reference->taper[i];
    kiss_fftr(reference->forward, windowed, side);
    for (unsigned i = 0; i < SPATIAL_BINS; ++i) {
        const kiss_fft_cpx weight = reference->weight[i];
        mid[i].r -= weight.r * side[i].r - weight.i * side[i].i;
        mid[i].i -= weight.r * side[i].i + weight.i * side[i].r;
    }
    kiss_fftri(reference->inverse, mid, windowed);
    for (unsigned i = 0; i < SPATIAL_N; ++i) {
        const float taper = reference->taper[i];
        reference->sum[i] += windowed[i] * taper / SPATIAL_N;
        reference->norm[i] += taper * taper;
    }
    unsigned emitted = 0;
    if (reference->trim) {
        reference->trim -= SPATIAL_HOP;
    } else {
        for (unsigned i = 0; i < SPATIAL_HOP; ++i) {
            const float sample = reference->sum[i] * reference->gain / reference->norm[i];
            const float magnitude = fabsf(sample);
            const float knee = reference->knee;
            const float headroom = 32760.0f - knee;
            const float limited = magnitude <= knee ? magnitude : knee - headroom * expm1f((knee - magnitude) / headroom);
            output[i] = (int16_t)lrintf(copysignf(limited, sample));
        }
        emitted = SPATIAL_HOP;
    }

    const size_t remaining = (SPATIAL_N - SPATIAL_HOP) * sizeof(float);
    memmove(reference->mid, reference->mid + SPATIAL_HOP, remaining);
    memmove(reference->side, reference->side + SPATIAL_HOP, remaining);
    memmove(reference->sum, reference->sum + SPATIAL_HOP, remaining);
    memmove(reference->norm, reference->norm + SPATIAL_HOP, remaining);
    memset(reference->sum + SPATIAL_N - SPATIAL_HOP, 0, SPATIAL_HOP * sizeof(float));
    memset(reference->norm + SPATIAL_N - SPATIAL_HOP, 0, SPATIAL_HOP * sizeof(float));
    reference->used -= SPATIAL_HOP;
    return emitted;
}

#endif
