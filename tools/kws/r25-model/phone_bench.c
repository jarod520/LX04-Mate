/* Isolated benchmark only. Reads fixed length synthetic mono PCM16 windows on stdin.
 * Uses the epoch 13 token IDs and shapes, never opens the microphone or gateway. */
#include <dlfcn.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "onnxruntime_c_api.h"
#include "fbank.h"

static const OrtApi *ort;
static OrtEnv *env;
static OrtMemoryInfo *cpu;
static OrtSessionOptions *opts;
static OrtAllocator *allocator;
static void check(OrtStatus *s) {
    if (s) {
        fprintf(stderr,"%s\n",ort->GetErrorMessage(s));
        ort->ReleaseStatus(s);
        exit(2);
    }
}
static double ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return t.tv_sec*1000.0 + t.tv_nsec*1e-6;
}
static OrtSession *open_session(const char *path) {
    OrtSession *s=NULL;
    check(ort->CreateSession(env,path,opts,&s));
    return s;
}
static OrtValue *input(void *p, size_t size, int64_t *shape, size_t rank, int integer) {
    OrtValue *v=NULL;
    check(ort->CreateTensorWithDataAsOrtValue(cpu,p,size,shape,rank,
        integer ? ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64 : ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,&v));
    return v;
}
static float *data(OrtValue *v, size_t expected) {
    OrtTensorTypeAndShapeInfo *shape=NULL;
    size_t count;
    ONNXTensorElementDataType type;
    check(ort->GetTensorTypeAndShape(v,&shape));
    check(ort->GetTensorShapeElementCount(shape,&count));
    check(ort->GetTensorElementType(shape,&type));
    ort->ReleaseTensorTypeAndShapeInfo(shape);
    if (count!=expected || type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) exit(3);
    void *p=NULL;
    check(ort->GetTensorMutableData(v,&p));
    return p;
}
enum { N=39, F=48, D=320, K=9, V=263 };
static char *in[N], *out[N];
static void encode(OrtSession *s,float *features,float *result) {
    OrtValue *values[N]={0}, *outputs[N];
    for (int i=1;i<N;i++) {
        OrtTypeInfo *info;
        const OrtTensorTypeAndShapeInfo *tensor;
        int64_t dims[6];
        size_t rank;
        ONNXTensorElementDataType type;
        check(ort->SessionGetInputTypeInfo(s,i,&info));
        check(ort->CastTypeInfoToTensorInfo(info,&tensor));
        check(ort->GetDimensionsCount(tensor,&rank));
        if(rank>6) exit(4);
        check(ort->GetDimensions(tensor,dims,rank));
        check(ort->GetTensorElementType(tensor,&type));
        for(size_t j=0;j<rank;j++) if(dims[j]<0) dims[j]=1;
        check(ort->CreateTensorAsOrtValue(allocator,dims,rank,type,values+i));
        void *p=NULL;
        check(ort->GetTensorMutableData(values[i],&p));
        size_t bytes=type==ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64?8:4;
        for(size_t j=0;j<rank;j++) bytes*=dims[j];
        memset(p,0,bytes);
        ort->ReleaseTypeInfo(info);
    }
    for(int j=0;j<6;j++){
        values[0]=input(features+j*32*80,45*80*sizeof(float),(int64_t[]){1,45,80},3,0);
        memset(outputs,0,sizeof outputs);
        check(ort->Run(s,NULL,(const char *const *)in,(const OrtValue *const *)values,N,
                       (const char *const *)out,N,outputs));
        memcpy(result+j*8*D,data(outputs[0],8*D),8*D*sizeof(float));
        ort->ReleaseValue(outputs[0]);
        for(int k=0;k<N;k++)ort->ReleaseValue(values[k]);
        for(int k=1;k<N;k++)values[k]=outputs[k];
    }
    for(int i=1;i<N;i++)ort->ReleaseValue(values[i]);
}
static float score(float *logp,int chen){
    int seq[]={131,250,88,249,179,124,chen?79:182,chen?200:203};
    float dp[9]={0};
    for(int j=1;j<=8;j++)dp[j]=-INFINITY;
    for(int f=0;f<F;f++){
        for(int j=8;j>=1;j--){
            int k=j-1+(j==8 && chen);
            float emit=dp[j-1]+logp[(f*K+k)*V+seq[j-1]];
            float stay=dp[j];
            if(j<8)stay+=logp[(f*K+j+(j==7 && chen))*V];
            dp[j]=fmaxf(emit,stay);
        }
    }
    return dp[8];
}
int main(int argc,char **argv) {
    if(argc!=4)return 1;
    void *lib=dlopen("libonnxruntime.so",RTLD_NOW);
    if(!lib)return 2;
    const OrtApiBase *(*base)(void)=dlsym(lib,"OrtGetApiBase");
    if(!base || !(ort=base()->GetApi(17)))return 2;
    check(ort->CreateEnv(ORT_LOGGING_LEVEL_ERROR,"offline",&env));
    check(ort->CreateSessionOptions(&opts));
    check(ort->SetIntraOpNumThreads(opts,1));
    check(ort->SetInterOpNumThreads(opts,1));
    check(ort->CreateCpuMemoryInfo(OrtArenaAllocator,OrtMemTypeDefault,&cpu));
    check(ort->GetAllocatorWithDefaultOptions(&allocator));
    OrtSession *enc=open_session(argv[1]),*dec=open_session(argv[2]),*join=open_session(argv[3]);
    size_t ni,no;
    check(ort->SessionGetInputCount(enc,&ni));
    check(ort->SessionGetOutputCount(enc,&no));
    if(ni!=N || no!=N)return 3;
    for(int i=0;i<N;i++){
        check(ort->SessionGetInputName(enc,i,allocator,in+i));
        check(ort->SessionGetOutputName(enc,i,allocator,out+i));
    }
    int64_t ids[K][2]={{-1,0},{0,131},{131,250},{250,88},{88,249},{249,179},{179,124},{124,182},{124,79}};
    OrtValue *tokens=input(ids,sizeof ids,(int64_t[]){K,2},2,1),*decoded=NULL;
    const char *din[]={"y"},*dout[]={"decoder_out"};
    check(ort->Run(dec,NULL,din,(const OrtValue *const *)&tokens,1,dout,1,&decoded));
    float *contexts=data(decoded,K*D);
    static int16_t pcm[32960];
    static float features[206*80],hidden[F*D],a[F*K*D],b[F*K*D];
    for(int f=0;f<F;f++)memcpy(b+f*K*D,contexts,K*D*sizeof(float));
    OrtValue *pair[]={input(a,sizeof a,(int64_t[]){F*K,D},2,0),
                      input(b,sizeof b,(int64_t[]){F*K,D},2,0)};
    const char *jin[]={"encoder_out","decoder_out"},*jout[]={"logit"};
    size_t bytes;
    while((bytes=fread(pcm,1,sizeof pcm,stdin))){
        if(bytes!=sizeof pcm)return 5;
        double start=ms();
        int frames;
        if(fbank_extract(pcm,32960,features,&frames)||frames!=206)return 6;
        double fb=ms();
        encode(enc,features,hidden);
        double end=ms();
        for(int i=0;i<F*K;i++)memcpy(a+i*D,hidden+(i/K)*D,D*sizeof(float));
        OrtValue *y=NULL;
        check(ort->Run(join,NULL,jin,(const OrtValue *const *)pair,2,jout,1,&y));
        float *z=data(y,F*K*V);
        for(int i=0;i<F*K;i++){
            float *v=z+i*V,m=v[0],sum=0;
            for(int j=1;j<V;j++)m=fmaxf(m,v[j]);
            for(int j=0;j<V;j++)sum+=expf(v[j]-m);
            m+=logf(sum);
            for(int j=0;j<V;j++)v[j]-=m;
        }
        float target=score(z,0),rival=score(z,1);
        double done=ms();
        printf("%.3f %.3f %.1f %.1f %.1f %.1f\n",target,target-rival,fb-start,end-fb,done-end,done-start);
        fflush(stdout);
        ort->ReleaseValue(y);
    }
    return ferror(stdin)?7:0;
}
