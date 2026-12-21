/*
 * fbank.h -- Log-Mel filterbank (Fbank) feature extraction, portable C99.
 *
 * Reimplements lhotse's native Fbank (lhotse.features.kaldi.layers.
 * Wav2LogFilterBank, torchaudio-compatible mel scale) exactly as used by
 * the LX04 wake-word verifier (verifier_service.py):
 *   Fbank(FbankConfig(num_mel_bins=80)) on float32 samples in [-1, 1)
 *   obtained as int16 PCM / 32768.0, sampling rate 16000 Hz.
 *
 * Only dependency is libm. No FFTW, no external libraries.
 * All internal arithmetic is double; outputs are float32, matching
 * lhotse's float32 output within float32 rounding.
 */
#ifndef FBANK_H
#define FBANK_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Fixed configuration (matches lhotse FbankConfig defaults + num_mel_bins=80). */
#define FBANK_SAMPLING_RATE 16000
#define FBANK_FRAME_LEN     400   /* 25 ms @ 16 kHz */
#define FBANK_FRAME_SHIFT   160   /* 10 ms @ 16 kHz */
#define FBANK_FFT_LEN       512   /* next_power_of_2(400) */
#define FBANK_NUM_MEL       80
#define FBANK_NUM_FFT_BINS  257   /* FFT_LEN/2 + 1 (rfft output) */

/*
 * Number of frames lhotse produces for n_samples input samples
 * (snip_edges=False): num_frames = (n_samples + shift/2) / shift.
 * Returns 0 if n_samples <= 0.
 */
int fbank_num_frames(int n_samples);

/*
 * Extract log-Mel filterbank features from 16 kHz mono int16 PCM.
 *
 *   pcm        input samples (little-endian int16, host byte order)
 *   n_samples  number of input samples; must be >= FBANK_FRAME_LEN (400).
 *              Shorter inputs are rejected because lhotse's reflect padding
 *              is only well-defined for inputs at least one frame long.
 *   out        output buffer, must hold fbank_num_frames(n_samples) * 80
 *              floats, row-major: out[frame * 80 + mel_bin].
 *   out_frames if non-NULL, receives the number of frames written.
 *
 * Returns 0 on success, -1 on bad arguments (NULL pointers,
 * n_samples < 400).
 *
 * The feature computation is, per frame:
 *   1. reflect-pad the whole waveform (120 samples left, right pad sized
 *      so the last frame fits), then slice frames every 160 samples;
 *   2. remove the DC offset (subtract the frame mean);
 *   3. pre-emphasis, per frame, with the first sample replicated:
 *      y[0] = 0.03 * x[0], y[i] = x[i] - 0.97 * x[i-1];
 *   4. Povey window: (0.5 - 0.5*cos(2*pi*n/399))^0.85;
 *   5. zero-pad to 512, rFFT, power spectrum |X|^2 (bins 0..256);
 *   6. 80 triangular mel filters (torchaudio/Kaldi scale, low 20 Hz,
 *      high 7600 Hz = 8000-400, FFT bin 256 weight 0);
 *   7. log(max(mel_energy, float32 eps)) with natural log.
 */
int fbank_extract(const int16_t *pcm, int n_samples, float *out,
                  int *out_frames);

#ifdef __cplusplus
}
#endif

#endif /* FBANK_H */
