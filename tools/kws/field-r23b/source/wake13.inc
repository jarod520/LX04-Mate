#include <arm_neon.h>
/* Streaming 40-bin network, 16kHz mono. Include once from fbank.c. */
#include <string.h>
#include "wake13.h"
#include "wake19.h"
float logit19=-1000;
static float history13[88][40];
static void frame13(const int16_t *p,float *out){
    double a[512]={0},b[512]={0},mu=0;
    for(int j=0;j<400;j++)mu+=p[j];
    mu/=400;
    for(int j=0;j<400;j++)a[j]=((p[j]-mu)-.97*(p[j?j-1:0]-mu))*w13win[j]/819.2;
    fft_radix2(a,b,512);
    memset(out,0,40*sizeof(float));
    for(int j=0;j<257;j++){
        float pow=(float)(a[j]*a[j]+b[j]*b[j]);
        for(int k=0;k<40;k++)out[k]+=pow*w13mel[j*40+k];
    }
    for(int k=0;k<40;k++)out[k]=logf(fmaxf(1e-10f,out[k]));
}
static void layer13(const float*restrict x,int n,int in,int out,int stride,
                   const float*restrict k,const float*restrict b,float*restrict y){
    for(int j=0;j<n;j+=stride,y+=out){
        for(int r=0;r<out;r+=16){
            float32x4_t a0=vld1q_f32(b+r),a1=vld1q_f32(b+r+4),a2=vld1q_f32(b+r+8),a3=vld1q_f32(b+r+12);
            for(int h=-2;h<=2;h++){
                if(j+h<0||j+h>=n)continue;
                const float *w=k+(h+2)*in*out+r;
                for(int d=0;d<in;d++,w+=out){
                    float v=x[(j+h)*in+d];
                    a0=vmlaq_n_f32(a0,vld1q_f32(w),v);a1=vmlaq_n_f32(a1,vld1q_f32(w+4),v);
                    a2=vmlaq_n_f32(a2,vld1q_f32(w+8),v);a3=vmlaq_n_f32(a3,vld1q_f32(w+12),v);
                }
            }
            float32x4_t z=vdupq_n_f32(0);
            vst1q_f32(y+r,vmaxq_f32(a0,z));vst1q_f32(y+r+4,vmaxq_f32(a1,z));
            vst1q_f32(y+r+8,vmaxq_f32(a2,z));vst1q_f32(y+r+12,vmaxq_f32(a3,z));
        }
    }
}
/* Input includes 40 samples of context on both sides of each 80ms hop. */
float step13(const int16_t *pcm,int active){
    static int initialized=0;
    if(!initialized){
        for(int t=0;t<88;t++)for(int k=0;k<40;k++)history13[t][k]=-23.025851f;
        initialized=1;
    }
    memmove(history13,history13+4,84*40*sizeof(float));
    for(int j=0;j<4;j++)frame13(pcm+320*j,history13[84+j]);
    logit19=-1000; if(!active)return -1000;
    float x[3520],y[2112],m[40]={0};
    for(int t=0;t<88;t++)for(int j=0;j<40;j++)m[j]+=history13[t][j];
    for(int t=0;t<88;t++)for(int j=0;j<40;j++){
        float v=(history13[t][j]-m[j]/88)/3;
        x[t*40+j]=v<-4?-4:v>4?4:v;
    }
    float t19[3520];
    layer13(x,88,40,48,2,w19k0,w19b0,y);
    layer13(y,44,48,64,2,w19k1,w19b1,t19);
    layer13(t19,22,64,64,2,w19k2,w19b2,y);
    layer13(y,11,64,64,1,w19k3,w19b3,t19);
    float logits[3]={w19bias[0],w19bias[1],w19bias[2]};
    for(int j=0;j<704;j++)for(int r=0;r<3;r++)logits[r]+=t19[j]*w19head[j*3+r];
    float mx=fmaxf(logits[0],logits[2]);
    logit19=logits[1]-mx-logf(expf(logits[0]-mx)+expf(logits[2]-mx));
    layer13(x,88,40,48,2,w13k0,w13b0,y);
    layer13(y,44,48,64,2,w13k1,w13b1,x);
    layer13(x,22,64,64,2,w13k2,w13b2,y);
    layer13(y,11,64,64,1,w13k3,w13b3,x);
    float v=w13bias[0];
    for(int j=0;j<704;j++)v+=x[j]*w13head[j];
    return v;
}
#ifdef CHECK13
#include <stdio.h>
#include <time.h>
int main(void){
    int16_t p[1360]={0};
    clock_t st=clock();int n=0;
    if(fread(p+40,2,1280,stdin)!=1280)return 1;
    do{
        if(fread(p+1320,2,40,stdin)!=40)break;
        float v=step13(p,1);
        n++;
        printf("%d %.6f %.6f\n",n*80,v,logit19);
        memmove(p,p+1280,80*sizeof(int16_t));
    }while(fread(p+80,2,1240,stdin)==1240);
    fprintf(stderr,"cpu_ms_per_hop %.3f\n",1000.*(clock()-st)/CLOCKS_PER_SEC/n);
}
#endif
