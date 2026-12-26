#include <immintrin.h>
typedef __m128 float32x4_t;
#define vld1q_f32 _mm_loadu_ps
#define vst1q_f32 _mm_storeu_ps
#define vmaxq_f32 _mm_max_ps
#define vdupq_n_f32 _mm_set1_ps
#define vmlaq_n_f32(a,b,x) _mm_add_ps((a),_mm_mul_ps((b),_mm_set1_ps(x)))
