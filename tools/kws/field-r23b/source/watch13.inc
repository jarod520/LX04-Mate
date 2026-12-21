/* Secondary detector reads the same ring without blocking the audio pump.
 * The main thread owns verification and all writes to the gateway.
 * R25: trigger / anchor policy lives in anchor25.h (pure state machine):
 *  - baseline strong wake13 ticket, wake19 ticket, consensus and cross24;
 *  - optional weak/spike ticket (WAKE13_WEAK=1, default) that never blocks
 *    a later strong ticket and adds `"alt_fed_samples"` when a tail anchor
 *    differs from the spike anchor (dual-anchor review in gate5.c). */
extern float step13(const int16_t*,int);
extern float logit19;
#include "anchor25.h"
static int altpipe[2];
static volatile int end_alt;
static void *watch13(void *unused){
    (void)unused;
    int16_t hop[1360];
    float recent[6]={0},fast[6]={0};
    int warm=0,hold=0;
    Anchor25 st;
    anchor25_reset(&st);
    uint64_t end=1280,blocked=0;
    int weak=g_wake13_weak;
    while(!__atomic_load_n(&end_alt,__ATOMIC_ACQUIRE)){
        pthread_mutex_lock(&g_ring_mu);
        uint64_t available=g_write_pos/2;
        pthread_mutex_unlock(&g_ring_mu);
        if(available<end+40){usleep(2000);continue;}
        if(available>end+16000){
            end=((available-40)/1280)*1280;
            warm=hold=0;
            anchor25_reset(&st);
            memset(recent,0,sizeof recent);memset(fast,0,sizeof fast);
            log_msg("[wake13] delayed; reset window\n");
        }
        uint64_t start=end>=1320?end-1320:0;
        int pad=end>=1320?0:40;
        if(pad)memset(hop,0,80);
        size_t got=ring_extract(start*2,(end+40)*2,(uint8_t*)(hop+pad));
        if(got!=sizeof(hop)-pad*2){end+=1280;warm=0;continue;}
        if(pcm_rms((uint8_t*)hop,sizeof hop)>.0015)hold=6;
        if(warm<22)warm++;
        float v=step13(hop,hold>0 && warm>=12 && end>=blocked);
        if(hold)hold--;
        memmove(recent,recent+1,5*sizeof(float));
        recent[5]=v;memmove(fast,fast+1,5*sizeof(float));fast[5]=logit19;
        int nv=0,of=0;float mx=-1000;
        for(int j=0;j<6;j++){
            if(fast[j]>5.f)nv++;
            if(fast[j]>mx){mx=fast[j];of=5-j;}
        }
        int votes=0,high=0,ge5=0;float best=-1000;int off=0;
        for(int j=0;j<6;j++){
            if(recent[j]>7.f)votes++;
            if(recent[j]>11.f)high++;
            if(recent[j]>5.f)ge5++;
            if(recent[j]>best){best=recent[j];off=5-j;}
        }
        int out_alt=0;
        if(anchor25_step(&st,end,votes,high,best,off,ge5,v,
                         nv,mx,mx>=6.f,of,weak,&out_alt)){
            char msg[384],tail[96];
            int c24=st.fast_path?0:st.cross24;
            if(out_alt)
                snprintf(tail,sizeof tail,",\"alt_fed_samples\":%llu",
                    (unsigned long long)st.alt_anchor);
            else tail[0]='\0';
            int len=snprintf(msg,sizeof msg,
                "{\"event\":\"keyword\",\"keyword\":\"%s\",\"fed_samples\":%llu,\"fed_ms\":%llu,\"tier\":\"real\",\"source\":\"%s\",\"consensus\":%d,\"strong19\":%d,\"cross24\":%d,\"t_wall_ms\":%llu%s}\n",
                KW_WAKE_UTF8,(unsigned long long)st.anchor,(unsigned long long)(st.anchor/16),st.fast_path?"wake19":"wake13",st.strong,st.fast_path && st.peak>=7.f,c24,(unsigned long long)lat_wall_ms(),tail);
            if(len>0 && len<(int)sizeof msg){
                ssize_t w=write(altpipe[1],msg,(size_t)len);
                if(w==len)log_msg("[wake13] candidate fed=%llu peak=%.2f cross24=%d weak=%d alt=%llu\n",
                    (unsigned long long)st.anchor,st.peak,c24,st.weak_only,
                    (unsigned long long)(out_alt?st.alt_anchor:0));
            }
            anchor25_reset(&st);
            blocked=end+16000;
            memset(recent,0,sizeof recent);memset(fast,0,sizeof fast);
        }
        end+=1280;
    }
    return NULL;
}
