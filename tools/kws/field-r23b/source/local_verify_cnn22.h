/* local_verify_cnn22.h -- On-device CNN temporal-head verifier (LX04 Approach 22).
 *
 * Frozen live Zipformer encoder (128-dim ONNX) + CNN temporal head
 * (seg22_u22_hn8_s2, trained on deployed 2.5 s segments):
 *   PCM (16 kHz mono int16) -> fbank (80-dim log-Mel) -> encoder ONNX
 *   -> sequence (T,128) -> standardize per-dim -> Conv1d(128->64, k=5, pad=2)
 *   -> ReLU -> max-pool over valid frames -> Linear(64->64) -> ReLU
 *   -> Linear(64->1) -> sigmoid -> P(wake).
 *
 * The ORT shared library (libonnxruntime.so, already on the device in the
 * kws dir) is loaded with dlopen at runtime.
 */
#ifndef LOCAL_VERIFY_CNN22_H
#define LOCAL_VERIFY_CNN22_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Initialize the CNN verifier. onnx_path is the encoder ONNX file
 * (FP32 or INT8 128-dim). num_threads is the ORT intra-op thread count
 * (3 recommended). Returns 0 on success, -1 on error. */
int local_verify_cnn22_init(const char *onnx_path, int num_threads);

/* Run the CNN verifier on 16 kHz mono int16 PCM (n_samples >= 400).
 * Returns P(wake) in [0, 1], or a negative value on error.
 * If out_ms is non-NULL, it receives the inference time in milliseconds.
 * If out_frames is non-NULL, it receives the encoder frame count. */
float local_verify_cnn22_score(const int16_t *pcm, int n_samples,
                             double *out_ms, int *out_frames);

/* Release the ORT session/env. (Does NOT dlclose the library, same as
 * local_verify.c -- dlclose segfaults on this device.) */
void local_verify_cnn22_close(void);

const char *local_verify_cnn22_ort_version(void);
unsigned local_verify_cnn22_ort_api_version(void);

#ifdef __cplusplus
}
#endif

#endif /* LOCAL_VERIFY_CNN22_H */
