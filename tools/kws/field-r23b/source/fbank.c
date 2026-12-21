/*
 * fbank.c -- Log-Mel filterbank (Fbank) feature extraction, portable C99.
 *
 * Exact reimplementation of lhotse's native Fbank
 * (lhotse.features.kaldi.layers.Wav2LogFilterBank, torchaudio-compatible
 * mel scale) as used by the LX04 wake-word verifier:
 *   Fbank(FbankConfig(num_mel_bins=80))
 *   samples = int16 PCM cast to float32 / 32768.0, sampling_rate 16000.
 *
 * Only libm is used. Internal arithmetic is double; output is float32.
 *
 * Reference (read from lhotse):
 *   features/kaldi/extractors.py  (FbankConfig, Fbank.extract)
 *   features/kaldi/layers.py      (Wav2Win, Wav2FFT, Wav2LogFilterBank,
 *                                  _get_strided_batch, create_frame_window,
 *                                  get_mel_banks, lin2mel, next_power_of_2)
 *   utils.py                      (EPSILON = 1e-10)
 * See fbank_spec.md for the full parameter record.
 */
#include "fbank.h"

#include <float.h>
#include <math.h>
#include <stddef.h>

/* M_PI is not part of strict ISO C99; define it locally. */
#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ---- fixed parameters (lhotse FbankConfig defaults, num_mel_bins=80) ---- */
#define FBANK_PREEMPH   0.97
#define FBANK_LOW_FREQ  20.0
#define FBANK_HIGH_FREQ 7600.0   /* -400.0 means nyquist - 400 = 8000 - 400 */
#define FBANK_NPAD_LEFT ((FBANK_FRAME_LEN - FBANK_FRAME_SHIFT) / 2)  /* 120 */

/* Log floor: lhotse clamps mel energy to float32 eps before log():
 *   torch.max(pow_spec, self._eps).log(), _eps = torch.finfo(float).eps
 * log(FLT_EPSILON) = -15.942385... */
#define FBANK_LOG_FLOOR 1.1920928955078125e-07  /* FLT_EPSILON */

/* ---- lazily built static tables (window + mel filterbank) ---- */
static double g_window[FBANK_FRAME_LEN];
/* mel weights: g_mel[fft_bin][mel_bin], fft_bin 0..255; bin 256 is 0. */
static double g_mel[FBANK_FFT_LEN / 2][FBANK_NUM_MEL];
static int g_tables_ready = 0;

static double lin2mel(double x) { return 1127.0 * log(1.0 + x / 700.0); }

static void build_tables(void) {
    int n, b, j;
    double mel_low, mel_high, delta, fft_bin_width;

    /* Povey window: torch.hann_window(N, periodic=False) ** 0.85.
     * hann_window(N, periodic=False)[n] = 0.5 - 0.5*cos(2*pi*n/(N-1)). */
    for (n = 0; n < FBANK_FRAME_LEN; n++) {
        double hann = 0.5 - 0.5 * cos(2.0 * M_PI * (double)n /
                                      (double)(FBANK_FRAME_LEN - 1));
        g_window[n] = pow(hann, 0.85);
    }

    /* Torchaudio-compatible mel banks (lhotse get_mel_banks):
     * bins[b][j] = max(0, min(up_slope, down_slope)) over mel-domain
     * triangular filters; j = 0..255 (num_fft_bins = FFT_LEN/2). */
    fft_bin_width = (double)FBANK_SAMPLING_RATE / (double)FBANK_FFT_LEN; /* 31.25 */
    mel_low = lin2mel(FBANK_LOW_FREQ);
    mel_high = lin2mel(FBANK_HIGH_FREQ);
    delta = (mel_high - mel_low) / (double)(FBANK_NUM_MEL + 1);
    for (b = 0; b < FBANK_NUM_MEL; b++) {
        double left = mel_low + (double)b * delta;
        double center = mel_low + (double)(b + 1) * delta;
        double right = mel_low + (double)(b + 2) * delta;
        for (j = 0; j < FBANK_FFT_LEN / 2; j++) {
            double mel_j = lin2mel(fft_bin_width * (double)j);
            double up = (mel_j - left) / (center - left);
            double down = (right - mel_j) / (right - center);
            double w = up < down ? up : down;
            g_mel[j][b] = w > 0.0 ? w : 0.0;
        }
    }

    g_tables_ready = 1;
}

/* ---- iterative radix-2 FFT, in place, double precision ---- */
static void fft_radix2(double *re, double *im, int n) {
    int i, j, len, half, k;
    /* bit-reversal permutation */
    for (i = 1, j = 0; i < n; i++) {
        int bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            double t = re[i]; re[i] = re[j]; re[j] = t;
            t = im[i]; im[i] = im[j]; im[j] = t;
        }
    }
    for (len = 2; len <= n; len <<= 1) {
        double ang = -2.0 * M_PI / (double)len;
        double wr = cos(ang), wi = sin(ang);
        half = len >> 1;
        for (i = 0; i < n; i += len) {
            double cwr = 1.0, cwi = 0.0;
            for (k = 0; k < half; k++) {
                double ur = re[i + k], ui = im[i + k];
                double vr = re[i + k + half] * cwr - im[i + k + half] * cwi;
                double vi = re[i + k + half] * cwi + im[i + k + half] * cwr;
                re[i + k] = ur + vr;
                im[i + k] = ui + vi;
                re[i + k + half] = ur - vr;
                im[i + k + half] = ui - vi;
                /* advance twiddle */
                {
                    double nwr = cwr * wr - cwi * wi;
                    double nwi = cwr * wi + cwi * wr;
                    cwr = nwr;
                    cwi = nwi;
                }
            }
        }
    }
}

int fbank_num_frames(int n_samples) {
    if (n_samples <= 0) return 0;
    /* snip_edges=False: num_frames = (n_samples + shift/2) / shift */
    return (n_samples + FBANK_FRAME_SHIFT / 2) / FBANK_FRAME_SHIFT;
}

int fbank_extract(const int16_t *pcm, int n_samples, float *out,
                  int *out_frames) {
    int n_frames, f, i, b, k;
    double frame[FBANK_FRAME_LEN];
    double re[FBANK_FFT_LEN], im[FBANK_FFT_LEN];

    if (pcm == NULL || out == NULL) return -1;
    if (n_samples < FBANK_FRAME_LEN) return -1;

    if (!g_tables_ready) build_tables();

    n_frames = fbank_num_frames(n_samples);
    /* Total padded length is (n_frames-1)*shift + frame_len; the right
     * reflect pad is therefore (n_frames-1)*shift + frame_len - n - 120
     * samples (always in [41, 200] for n >= 400). The per-sample mapping
     * below needs no explicit npad_right value. */

    for (f = 0; f < n_frames; f++) {
        double mean = 0.0, prev;
        double pow_spec[FBANK_NUM_FFT_BINS];
        int base = f * FBANK_FRAME_SHIFT;  /* start in padded coordinates */

        /* 1. Slice one frame from the reflect-padded waveform.
         * Padded layout: [x[119]..x[0]] [x[0]..x[n-1]] [x[n-1]..x[n-npad_right]]
         * padded position p maps to:
         *   p < 120             -> x[119 - p]
         *   120 <= p < 120+n    -> x[p - 120]
         *   p >= 120+n          -> x[n - 1 - (p - 120 - n)]  (right reflect)
         * Samples are float32 pcm/32768.0, as in verifier_service.py. */
        for (i = 0; i < FBANK_FRAME_LEN; i++) {
            int p = base + i;
            int16_t s;
            if (p < FBANK_NPAD_LEFT) {
                s = pcm[FBANK_NPAD_LEFT - 1 - p];
            } else if (p < FBANK_NPAD_LEFT + n_samples) {
                s = pcm[p - FBANK_NPAD_LEFT];
            } else {
                s = pcm[n_samples - 1 - (p - FBANK_NPAD_LEFT - n_samples)];
            }
            frame[i] = (double)((float)s / 32768.0f);
        }

        /* 2. Remove DC offset: subtract the frame mean. */
        for (i = 0; i < FBANK_FRAME_LEN; i++) mean += frame[i];
        mean /= (double)FBANK_FRAME_LEN;
        for (i = 0; i < FBANK_FRAME_LEN; i++) frame[i] -= mean;

        /* 3. Pre-emphasis, per frame, first sample replicated:
         *    y[0] = x[0] - 0.97*x[0]; y[i] = x[i] - 0.97*x[i-1]. */
        prev = frame[0];
        frame[0] = frame[0] - FBANK_PREEMPH * prev;
        for (i = 1; i < FBANK_FRAME_LEN; i++) {
            double cur = frame[i];
            frame[i] = cur - FBANK_PREEMPH * prev;
            prev = cur;
        }

        /* 4. Povey window + zero-pad to FFT_LEN; 5. rFFT; power spectrum. */
        for (i = 0; i < FBANK_FFT_LEN; i++) {
            re[i] = 0.0;
            im[i] = 0.0;
        }
        for (i = 0; i < FBANK_FRAME_LEN; i++) re[i] = frame[i] * g_window[i];
        fft_radix2(re, im, FBANK_FFT_LEN);
        for (k = 0; k < FBANK_NUM_FFT_BINS; k++)
            pow_spec[k] = re[k] * re[k] + im[k] * im[k];

        /* 6. Mel filterbank (FFT bin 256 has weight 0, so sum k=0..255);
         *    7. log(max(energy, FLT_EPSILON)), natural log. */
        for (b = 0; b < FBANK_NUM_MEL; b++) {
            double e = 0.0;
            for (k = 0; k < FBANK_FFT_LEN / 2; k++)
                e += pow_spec[k] * g_mel[k][b];
            if (e < FBANK_LOG_FLOOR) e = FBANK_LOG_FLOOR;
            out[f * FBANK_NUM_MEL + b] = (float)log(e);
        }
    }

    if (out_frames != NULL) *out_frames = n_frames;
    return 0;
}

#include "wake13.inc"
