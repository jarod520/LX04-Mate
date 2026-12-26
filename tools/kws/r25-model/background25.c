/* Standalone offline parity check. Reads 3 x 1920 float parameters, then
 * complete 42 x 128 tensors. Never attaches to the live gate. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
static float mean[1920],sd[1920],weight[1920],x[42][128];

static double score(void){
    double dot=0, norm=0;
    for(int b=0;b<5;b++)for(int c=0;c<128;c++){
        float peak=-INFINITY,sum=0,var=0;
        for(int i=12+b*6;i<18+b*6;i++){
            float v=x[i][c];
            if(!isfinite(v))return NAN;
            sum+=v;
            if(v>peak)peak=v;
        }
        float avg=sum/6;
        for(int i=12+b*6;i<18+b*6;i++){
            float d=x[i][c]-avg;
            var+=d*d;
        }
        float values[]={avg,peak,sqrtf(var/6)};
        for(int k=0;k<3;k++){
            int j=b*384+128*k+c;
            if(!(sd[j]>0))return NAN;
            double z=((double)values[k]-mean[j])/sd[j];
            dot+=weight[j]*z;
            norm+=z*z;
        }
    }
    return dot/fmax(.001,sqrt(norm));
}

static int64_t ns(void){
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (int64_t)t.tv_sec*1000000000+t.tv_nsec;
}
int main(void){
    if(fread(mean,sizeof mean,1,stdin)!=1 || fread(sd,sizeof sd,1,stdin)!=1 ||
       fread(weight,sizeof weight,1,stdin)!=1)return 2;
    size_t n;
    int count=0;
    while((n=fread(x,1,sizeof x,stdin))){
        if(n!=sizeof x)return 3;
        int64_t start=ns();
        double y=score();
        double ms=(ns()-start)/1e6;
        if(!isfinite(y))return 4;
        printf("%d %.8f %.6f\n",count++,y,ms);
    }
    return !count || ferror(stdin);
}
