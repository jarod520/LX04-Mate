/* Isolated paired ARM timing probe for the fixed 176-frame verifier. */
#include "onnxruntime_c_api.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <math.h>
static const OrtApi *api;
static void check(OrtStatus *status){
    if(status){
        fprintf(stderr,"%s\n",api->GetErrorMessage(status));
        exit(2);
    }
}
static double ms(clockid_t c){
    struct timespec t;
    if(clock_gettime(c,&t))exit(3);
    return t.tv_sec*1000.+t.tv_nsec/1e6;
}
int main(int argc,char **argv){
    if(argc!=3 && !(argc==4 && !strcmp(argv[3],"stdin")))return 1;
    void *lib=dlopen("libonnxruntime.so",RTLD_NOW);
    if(!lib)return 2;
    const OrtApiBase *(*base)(void)=dlsym(lib,"OrtGetApiBase");
    if(!base || !(api=base()->GetApi(17)))return 3;
    OrtEnv *env;
    OrtSessionOptions *opt;
    OrtSession *session[2];
    check(api->CreateEnv(ORT_LOGGING_LEVEL_ERROR,"fixed",&env));
    check(api->CreateSessionOptions(&opt));
    check(api->SetIntraOpNumThreads(opt,1));
    check(api->SetSessionGraphOptimizationLevel(opt,ORT_DISABLE_ALL));
    for(int i=0;i<2;i++){
        double t=ms(CLOCK_MONOTONIC);
        check(api->CreateSession(env,argv[i+1],opt,&session[i]));
        printf("load %d %.3f\n",i,ms(CLOCK_MONOTONIC)-t);
        fflush(stdout);
    }
    OrtMemoryInfo *mem;
    check(api->CreateCpuMemoryInfo(OrtArenaAllocator,OrtMemTypeDefault,&mem));
    static float data[176*80],ref[42*128];
    int64_t len=176,dims[]={1,176,80},one=1;
    OrtValue *inputs[2];
    check(api->CreateTensorWithDataAsOrtValue(mem,data,sizeof data,dims,3,ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,&inputs[0]));
    check(api->CreateTensorWithDataAsOrtValue(mem,&len,sizeof len,&one,1,ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64,&inputs[1]));
    const char *names[]={"x","x_lens"},*outs[]={"encoder_out","encoder_out_lens"};
    uint32_t seed=345;
    for(int row=0;row<12;row++){
        if(argc==4){
            if(fread(data,1,sizeof data,stdin)!=sizeof data)return 7;
            for(int k=0;k<176*80;k++)if(!isfinite(data[k]))return 8;
        }else for(int k=0;k<176*80;k++){
            seed=seed*1664525u+1013904223u;
            data[k]=row?((int)(seed>>16)-32768)/2048.f:0;
        }
        for(int j=0;j<2;j++){
            int i=j^(row&1);
            OrtValue *out[2]={0};
            double start=ms(CLOCK_MONOTONIC),cpu=ms(CLOCK_THREAD_CPUTIME_ID);
            check(api->Run(session[i],NULL,names,(const OrtValue *const*)inputs,2,outs,2,out));
            cpu=ms(CLOCK_THREAD_CPUTIME_ID)-cpu;
            double wall=ms(CLOCK_MONOTONIC)-start;
            float *x;
            int64_t *n;
            check(api->GetTensorMutableData(out[1],(void**)&n));
            check(api->GetTensorMutableData(out[0],(void**)&x));
            OrtTensorTypeAndShapeInfo *info;
            size_t count=0;
            check(api->GetTensorTypeAndShape(out[0],&info));
            check(api->GetTensorShapeElementCount(info,&count));
            api->ReleaseTensorTypeAndShapeInfo(info);
            if(*n!=42 || count!=42*128)return 4;
            for(int k=0;k<42*128;k++)if(!isfinite(x[k]))return 5;
            if(!j)memcpy(ref,x,sizeof ref);
            else if(memcmp(ref,x,sizeof ref)){
                float diff=0;
                for(int k=0;k<42*128;k++)diff=fmaxf(diff,fabsf(ref[k]-x[k]));
                fprintf(stderr,"row=%d max_abs_diff=%.9g\n",row,diff);
                return 6;
            }
            printf("run %d %d %.3f %.3f\n",row,i,wall,cpu);
            fflush(stdout);
            api->ReleaseValue(out[0]);api->ReleaseValue(out[1]);
        }
    }
    if(argc==4 && (fgetc(stdin)!=EOF || ferror(stdin)))return 9;
    puts("exact 12");
    return 0;
}
