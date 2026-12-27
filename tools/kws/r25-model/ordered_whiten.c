/* Paired diagnostic only. Both heads consume the same verifier frames. */
#define WHITE25
#define bg25_init read_ordered
#include "ordered25.c"
#undef bg25_init

#define NW 270
static float projection[128][128], whitened[NW][8][128];

int bg25_init(void){
    char tag[8];
    if(read_ordered() || read_exact(tag,8) || memcmp(tag,"LX25WHT1",8) ||
       read_exact(projection,sizeof projection) ||
       read_exact(whitened,sizeof whitened))return -1;
    for(int i=0;i<128;i++)for(int j=0;j<128;j++)
        if(!isfinite(projection[i][j]))return -1;
    for(int i=0;i<NW;i++)for(int k=0;k<8;k++)for(int j=0;j<128;j++)
        if(!isfinite(whitened[i][k][j]))return -1;
    return 0;
}

void bg25_observe(const float *data,int frames,int route){
    if(frames!=42)return;
    struct timespec a,b;
    clock_gettime(CLOCK_MONOTONIC,&a);
    float plain=ordered_score(data,NREF,refs,NULL);
    float white=ordered_score(data,NW,whitened,projection);
    clock_gettime(CLOCK_MONOTONIC,&b);
    double ms=(b.tv_sec-a.tv_sec)*1000.+(b.tv_nsec-a.tv_nsec)/1e6;
    fprintf(stderr,"[white25] route=%d plain=%.7f white=%.7f\n",route,plain,white);
    fprintf(stderr,"[bg25] route=%d score=%.7f ms=%.6f\n",route,white,ms);
}
