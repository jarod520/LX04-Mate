/* Offline only. No call from the field gate. Returns a signed margin, not probability. */
#include <math.h>
#include "tail25_weights.h"
float tail25_margin(const float *enc, int frames) {
    if (!enc || frames != 42) return NAN;
    float score = tail25_b;
    for (int bin = 0; bin < 3; ++bin) {
        for (int c = 0; c < 128; ++c) {
            float total = 0;
            for (int t = 0; t < 5; ++t)
                total += enc[(27 + bin*5 + t)*128 + c];
            score += total * .2f * tail25_w[bin*128 + c];
        }
    }
    return score;
}
