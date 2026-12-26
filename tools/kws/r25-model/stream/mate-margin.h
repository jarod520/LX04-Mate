#pragma once
#include <algorithm>
#include <arm_neon.h>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

// Computes selected label-minus-blank logits, not calibrated probabilities.
class MatePhoneMargin {
  static constexpr int D=320, L=10;
  float contexts[L][D], weights[L][D], bias[L];
  bool ready=false;
  static float32x4_t Tanh(float32x4_t x) {
    x=vmaxq_f32(vdupq_n_f32(-5.f),vminq_f32(vdupq_n_f32(5.f),x));
    auto t=vmulq_f32(x,x);
    auto a=vaddq_f32(vdupq_n_f32(378.f),t);
    a=vmlaq_f32(vdupq_n_f32(17325.f),a,t);
    a=vmlaq_f32(vdupq_n_f32(135135.f),a,t);
    auto b=vmlaq_n_f32(vdupq_n_f32(3150.f),t,28.f);
    b=vmlaq_f32(vdupq_n_f32(62370.f),b,t);
    b=vmlaq_f32(vdupq_n_f32(135135.f),b,t);
    auto r=vrecpeq_f32(b);
    r=vmulq_f32(r,vrecpsq_f32(b,r));
    r=vmulq_f32(r,vrecpsq_f32(b,r));
    return vmulq_f32(vmulq_f32(x,a),r);
  }
 public:
  bool Load(const char *path) {
    ready=false;
    if(!path || !*path)return false;
    FILE *f=fopen(path,"rb");
    if(!f)return false;
    char tag[8];
    bool ok=fread(tag,1,8,f)==8 && !memcmp(tag,"LX25MAR1",8) &&
        fread(contexts,1,sizeof contexts,f)==sizeof contexts &&
        fread(weights,1,sizeof weights,f)==sizeof weights &&
        fread(bias,1,sizeof bias,f)==sizeof bias && fgetc(f)==EOF && !ferror(f);
    fclose(f);
    if(!ok)return false;
    for(int l=0;l<L;l++){
      if(!std::isfinite(bias[l]))return false;
      for(int k=0;k<D;k++)
        if(!std::isfinite(contexts[l][k])||!std::isfinite(weights[l][k]))return false;
    }
    ready=true;
    return true;
  }
  bool Score(const float *x, int frames, float &target, float &margin) const {
    if(!ready || !x || frames!=48)return false;
    float dp[2][9];
    for(auto &row:dp){
      std::fill(row,row+9,-INFINITY);
      row[0]=0;
    }
    for(int t=0;t<frames;t++){
      float evidence[L];
      for(int l=0;l<L;l++){
        float32x4_t acc=vdupq_n_f32(0.f);
        for(int k=0;k<D;k+=4){
          auto v=vaddq_f32(vld1q_f32(x+t*D+k),vld1q_f32(contexts[l]+k));
          acc=vmlaq_f32(acc,Tanh(v),vld1q_f32(weights[l]+k));
        }
        auto sum=vadd_f32(vget_low_f32(acc),vget_high_f32(acc));
        evidence[l]=bias[l]+vget_lane_f32(vpadd_f32(sum,sum),0);
      }
      for(int b=0;b<2;b++){
        for(int j=8;j>=1;j--){
          int label=j-1+(b && j>=7 ? 2 : 0);
          dp[b][j]=std::max(dp[b][j],dp[b][j-1]+evidence[label]);
        }
      }
    }
    target=dp[0][8];
    margin=target-dp[1][8];
    return std::isfinite(target)&&std::isfinite(margin);
  }
};
