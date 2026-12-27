/* Single-review diagnostic for the offline ARM lab. No change to gate state. */
#include <arm_neon.h>
#include <errno.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define NREF 68
static float center[128],refs[NREF][8][128];

static int read_exact(void *p,size_t bytes){
    unsigned char *out=p;
    while(bytes){
        ssize_t n=read(0,out,bytes);
        if(n<0 && errno==EINTR)continue;
        if(n<=0)return -1;
        out+=n;
        bytes-=n;
    }
    return 0;
}

int bg25_init(void){
    char tag[8];
    if(read_exact(tag,8) || memcmp(tag,"LX25ORD1",8) ||
       read_exact(center,sizeof center) || read_exact(refs,sizeof refs))return -1;
    for(int j=0;j<128;j++)if(!isfinite(center[j]))return -1;
    for(int i=0;i<NREF;i++)for(int k=0;k<8;k++)for(int j=0;j<128;j++)
        if(!isfinite(refs[i][k][j]))return -1;
    return 0;
}

static inline float dot(const float *x,const float *w){
    float32x4_t a=vdupq_n_f32(0.f),b=a;
    for(int k=0;k<128;k+=8){
        a=vmlaq_f32(a,vld1q_f32(x+k),vld1q_f32(w+k));
        b=vmlaq_f32(b,vld1q_f32(x+k+4),vld1q_f32(w+k+4));
    }
    a=vaddq_f32(a,b);
    float32x2_t z=vadd_f32(vget_low_f32(a),vget_high_f32(a));
    return vget_lane_f32(vpadd_f32(z,z),0);
}

static float ordered_score(const float *data,int count,const float bank[][8][128],
                           const float projection[][128]){
    float x[36][128],best=-INFINITY;
    for(int t=0;t<36;t++){
        for(int j=0;j<128;j++)x[t][j]=data[(t+6)*128+j]-center[j];
        if(projection){
            float raw[128];
            memcpy(raw,x[t],sizeof raw);
            for(int j=0;j<128;j++)x[t][j]=dot(raw,projection[j]);
        }
        float norm=dot(x[t],x[t]);
        if(!isfinite(norm))return NAN;
        float scale=1.f/fmaxf(1e-6f,sqrtf(norm));
        for(int j=0;j<128;j++)x[t][j]*=scale;
    }
    for(int i=0;i<count;i++){
        float dp[9]={0};
        for(int k=1;k<=8;k++)dp[k]=-INFINITY;
        for(int t=0;t<36;t++){
            for(int k=8;k>0;k--){
                float next=dp[k-1]+dot(x[t],bank[i][k-1]);
                if(next>dp[k])dp[k]=next;
            }
        }
        if(dp[8]>best)best=dp[8];
    }
    return best/8;
}

#ifndef WHITE25
void bg25_observe(const float *data,int frames,int route){
    if(frames!=42)return;
    struct timespec a,b;
    clock_gettime(CLOCK_MONOTONIC,&a);
    float value=ordered_score(data,NREF,refs,NULL);
    clock_gettime(CLOCK_MONOTONIC,&b);
    double ms=(b.tv_sec-a.tv_sec)*1000.+(b.tv_nsec-a.tv_nsec)/1e6;
    fprintf(stderr,"[bg25] route=%d score=%.7f ms=%.6f\n",route,value,ms);
}
#endif
